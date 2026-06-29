import os
import sys
import json
import random
import subprocess
import threading
import tempfile
import shutil
import time
from pathlib import Path
from flask import Flask, request, jsonify, send_from_directory, send_file
from flask_cors import CORS

STATIC_DIR = Path(__file__).parent / 'static'
app = Flask(__name__, static_folder=str(STATIC_DIR))
CORS(app)

VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm', '.m4v', '.ts', '.mts'}
FADE_TYPES = {'fade', 'fadeblack', 'fadewhite', 'dissolve', 'wipeleft', 'wiperight', 'circleopen', 'circleclose', 'smoothleft', 'smoothright', 'pixelize'}

# Output directory (default, can be changed via UI)
OUTPUT_DIR = Path(__file__).parent / "output"
OUTPUT_DIR.mkdir(exist_ok=True)
current_output_dir = OUTPUT_DIR

merge_progress = {}
merge_cancel_flags = {}
encoder_cache = None


def text_subprocess_kwargs():
    return {'text': True, 'encoding': 'utf-8', 'errors': 'replace'}


def get_ffmpeg_path():
    """Try to find ffmpeg in common locations."""
    candidates = ['ffmpeg', 'ffmpeg.exe']
    for c in candidates:
        if shutil.which(c):
            return c
    # Common install paths on Windows
    paths = [
        r'C:\ffmpeg\bin\ffmpeg.exe',
        r'C:\Program Files\ffmpeg\bin\ffmpeg.exe',
        r'C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe',
    ]
    for p in paths:
        if os.path.exists(p):
            return p
    return None


def get_available_encoders(ffmpeg):
    try:
        result = subprocess.run(
            [ffmpeg, '-hide_banner', '-encoders'],
            capture_output=True, timeout=15, **text_subprocess_kwargs()
        )
        if result.returncode == 0:
            return result.stdout
    except Exception:
        pass
    return ''


def get_video_encoder(ffmpeg):
    """Prefer GPU H.264 encoders, then fall back to CPU libx264."""
    global encoder_cache
    if encoder_cache:
        return encoder_cache

    encoders = get_available_encoders(ffmpeg)
    if 'h264_nvenc' in encoders:
        encoder_cache = {
            'name': 'h264_nvenc',
            'label': 'GPU NVIDIA NVENC',
            'args': ['-c:v', 'h264_nvenc', '-preset', 'p4', '-cq', '23', '-b:v', '0', '-pix_fmt', 'yuv420p']
        }
    elif 'h264_qsv' in encoders:
        encoder_cache = {
            'name': 'h264_qsv',
            'label': 'GPU Intel Quick Sync',
            'args': ['-c:v', 'h264_qsv', '-global_quality', '23', '-pix_fmt', 'nv12']
        }
    elif 'h264_amf' in encoders:
        encoder_cache = {
            'name': 'h264_amf',
            'label': 'GPU AMD AMF',
            'args': ['-c:v', 'h264_amf', '-quality', 'balanced', '-rc', 'cqp', '-qp_i', '23', '-qp_p', '23', '-pix_fmt', 'yuv420p']
        }
    else:
        encoder_cache = get_cpu_encoder()
    return encoder_cache


def get_cpu_encoder():
    return {
        'name': 'libx264',
        'label': 'CPU libx264',
        'args': ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset', 'fast']
    }


def get_videos_in_folder(folder_path):
    """Get all video files in a folder (non-recursive)."""
    try:
        folder = Path(folder_path)
        if not folder.exists() or not folder.is_dir():
            return []
        videos = [
            str(f) for f in folder.iterdir()
            if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS
        ]
        return videos
    except Exception as e:
        return []


def get_child_folders(folder_path):
    """Get direct child folders from a parent folder."""
    try:
        folder = Path(folder_path)
        if not folder.exists() or not folder.is_dir():
            return []
        return sorted([f.name for f in folder.iterdir() if f.is_dir()], key=str.lower)
    except Exception:
        return []


def safe_filename(name):
    """Make a folder name safe enough to use as a video filename."""
    cleaned = ''.join(c if c not in '<>:"/\\|?*' else '_' for c in name).strip()
    return cleaned or 'merged_video'


def get_video_info(video_path):
    """Get basic info about a video file."""
    ffmpeg = get_ffmpeg_path()
    if not ffmpeg:
        return {}
    ffprobe = ffmpeg.replace('ffmpeg', 'ffprobe').replace('ffmpeg.exe', 'ffprobe.exe')
    if not shutil.which(ffprobe) and not os.path.exists(ffprobe):
        ffprobe = 'ffprobe'
    try:
        result = subprocess.run(
            [ffprobe, '-v', 'quiet', '-print_format', 'json', '-show_format', '-show_streams', video_path],
            capture_output=True, timeout=10, **text_subprocess_kwargs()
        )
        if result.returncode == 0:
            info = json.loads(result.stdout)
            duration = float(info.get('format', {}).get('duration', 0))
            size = int(info.get('format', {}).get('size', 0))
            return {
                'duration': round(duration, 2),
                'size': size,
                'name': Path(video_path).name
            }
    except Exception:
        pass
    return {'name': Path(video_path).name, 'duration': 0, 'size': 0}


def get_video_duration(video_path, ffprobe='ffprobe'):
    """Get duration of a video in seconds."""
    try:
        result = subprocess.run(
            [ffprobe, '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
            capture_output=True, timeout=10, **text_subprocess_kwargs()
        )
        return float(result.stdout.strip())
    except Exception:
        return 0.0


def is_job_cancelled(job_id):
    if merge_cancel_flags.get(job_id):
        return True
    if '_sub_' in job_id:
        parent_job_id = job_id.split('_sub_', 1)[0]
        return merge_cancel_flags.get(parent_job_id, False)
    return False


def run_cancellable_process(cmd, job_id, timeout=600):
    """Run a process and allow the active merge job to stop it."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **text_subprocess_kwargs())
    deadline = time.time() + timeout if timeout else None
    try:
        while True:
            if deadline and time.time() > deadline:
                proc.kill()
                stdout, stderr = proc.communicate()
                return subprocess.CompletedProcess(cmd, -1, stdout, (stderr or '') + '\nProcess timed out.')

            if is_job_cancelled(job_id):
                proc.terminate()
                try:
                    stdout, stderr = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    stdout, stderr = proc.communicate()
                return subprocess.CompletedProcess(cmd, proc.returncode or -1, stdout, (stderr or '') + '\nStopped by user.')

            try:
                stdout, stderr = proc.communicate(timeout=0.5)
                return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                continue
    except Exception:
        proc.kill()
        raise


@app.route('/')
def index():
    return send_from_directory(str(STATIC_DIR), 'index.html')


@app.route('/style.css')
def serve_css():
    return send_from_directory(str(STATIC_DIR), 'style.css')


@app.route('/app.js')
def serve_js():
    return send_from_directory(str(STATIC_DIR), 'app.js')


@app.route('/api/check-ffmpeg')
def check_ffmpeg():
    ffmpeg = get_ffmpeg_path()
    encoder = get_video_encoder(ffmpeg) if ffmpeg else None
    return jsonify({
        'available': ffmpeg is not None,
        'path': ffmpeg,
        'encoder': encoder['name'] if encoder else '',
        'encoder_label': encoder['label'] if encoder else ''
    })


@app.route('/api/browse-folder', methods=['POST'])
def browse_folder():
    """Use tkinter to open a folder browser dialog."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        folder = filedialog.askdirectory(title='Chọn thư mục video')
        root.destroy()
        if folder:
            return jsonify({'success': True, 'path': folder})
        return jsonify({'success': False, 'path': ''})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/get-videos', methods=['POST'])
def get_videos():
    data = request.get_json()
    folder = data.get('folder', '')
    videos = get_videos_in_folder(folder)
    infos = []
    for v in videos[:50]:  # Limit to 50 for performance
        info = {'path': v, 'name': Path(v).name}
        infos.append(info)
    return jsonify({'videos': infos, 'count': len(videos)})


@app.route('/api/get-subfolders', methods=['POST'])
def get_subfolders():
    data = request.get_json()
    folder = data.get('folder', '')
    subfolders = get_child_folders(folder)
    return jsonify({
        'subfolders': subfolders[:200],
        'count': len(subfolders)
    })


@app.route('/api/browse-output-folder', methods=['POST'])
def browse_output_folder():
    """Open a folder dialog to select output directory."""
    global current_output_dir
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        folder = filedialog.askdirectory(title='Chon thu muc xuat video')
        root.destroy()
        if folder:
            current_output_dir = Path(folder)
            current_output_dir.mkdir(parents=True, exist_ok=True)
            return jsonify({'success': True, 'path': str(current_output_dir)})
        return jsonify({'success': False, 'path': str(current_output_dir)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/set-output-folder', methods=['POST'])
def set_output_folder():
    """Set output directory from a typed path."""
    global current_output_dir
    data = request.get_json()
    path = data.get('path', '').strip()
    if not path:
        return jsonify({'success': False, 'error': 'Duong dan trong!'})
    try:
        p = Path(path)
        p.mkdir(parents=True, exist_ok=True)
        current_output_dir = p
        return jsonify({'success': True, 'path': str(current_output_dir)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/merge', methods=['POST'])
def merge_videos():
    global current_output_dir
    data = request.get_json()
    folders = data.get('folders', [])
    output_name = data.get('output_name', 'merged_output')
    job_id = data.get('job_id', 'job_1')
    num_outputs = int(data.get('num_outputs', 1))
    use_thumbnail = data.get('use_thumbnail', False)
    folder_modes = data.get('folder_modes', [])  # per-folder mode: 'random' or 'sequential'
    use_fade = data.get('use_fade', False)
    fade_type = data.get('fade_type', 'fade')
    fade_duration = float(data.get('fade_duration', 1.0))
    if fade_type not in FADE_TYPES:
        fade_type = 'fade'
    fade_duration = max(0.5, min(5.0, fade_duration))  # Clamp between 0.5 and 5.0 seconds
    merger_mode = data.get('merger_mode', 'multi')

    if len(folders) < 2:
        return jsonify({'success': False, 'error': 'Cần ít nhất 2 folder!'})

    ffmpeg = get_ffmpeg_path()
    if not ffmpeg:
        return jsonify({'success': False, 'error': 'Không tìm thấy FFmpeg! Hãy cài FFmpeg và thêm vào PATH.'})

    # Ensure folder_modes has same length as folders
    while len(folder_modes) < len(folders):
        folder_modes.append('random')

    # Start merge in background
    merge_progress[job_id] = {
        'status': 'running',
        'progress': 0,
        'message': 'Đang bắt đầu...',
        'outputs': [],
        'errors': []
    }
    merge_cancel_flags[job_id] = False

    if merger_mode == 'single':
        # Validate folders and get videos
        folder_videos = []
        for i, folder in enumerate(folders):
            videos = get_videos_in_folder(folder)
            if not videos:
                return jsonify({'success': False, 'error': f'Folder {i+1} không có video nào!'})
            folder_videos.append(videos)

        thread = threading.Thread(
            target=do_merge,
            args=(job_id, folder_videos, output_name, num_outputs, ffmpeg, current_output_dir, use_thumbnail, folder_modes, use_fade, fade_type, fade_duration)
        )
    else:
        parent_folders = [Path(folder) for folder in folders]
        child_sets = []
        for i, parent in enumerate(parent_folders):
            child_names = get_child_folders(parent)
            if not child_names:
                return jsonify({'success': False, 'error': f'Thư mục {i+1} không có thư mục con nào!'})
            child_sets.append(set(child_names))

        expected_children = child_sets[0]
        for i, child_set in enumerate(child_sets[1:], start=2):
            if child_set != expected_children:
                missing = sorted(expected_children - child_set)
                extra = sorted(child_set - expected_children)
                detail = []
                if missing:
                    detail.append('thiếu: ' + ', '.join(missing[:5]))
                if extra:
                    detail.append('dư: ' + ', '.join(extra[:5]))
                suffix = ' (' + '; '.join(detail) + ')' if detail else ''
                return jsonify({'success': False, 'error': f'Tên thư mục con ở Thư mục {i} không khớp với Thư mục 1{suffix}'})

        merge_tasks = []
        for child_name in sorted(expected_children, key=str.lower):
            folder_videos = []
            for i, parent in enumerate(parent_folders):
                videos = get_videos_in_folder(parent / child_name)
                if not videos:
                    return jsonify({'success': False, 'error': f'Thư mục {i+1}\\{child_name} không có video nào!'})
                folder_videos.append(videos)

            child_num_outputs = num_outputs
            sequential_counts = [
                len(videos)
                for idx, videos in enumerate(folder_videos)
                if idx < len(folder_modes) and folder_modes[idx] == 'sequential'
            ]
            if sequential_counts:
                child_num_outputs = min(sequential_counts)

            merge_tasks.append({
                'folder_name': child_name,
                'folder_videos': folder_videos,
                'output_name': safe_filename(child_name),
                'out_dir': current_output_dir / child_name,
                'num_outputs': child_num_outputs
            })

        thread = threading.Thread(
            target=do_multi_merge,
            args=(job_id, merge_tasks, ffmpeg, use_thumbnail, folder_modes, use_fade, fade_type, fade_duration)
        )
    thread.daemon = True
    thread.start()

    return jsonify({'success': True, 'job_id': job_id})


def do_merge(
    job_id,
    folder_videos,
    output_name,
    num_outputs,
    ffmpeg,
    out_dir,
    use_thumbnail,
    folder_modes=None,
    use_fade=False,
    fade_type='fade',
    fade_duration=1.0,
    progress_job_id=None,
    progress_prefix=None,
    progress_start=0,
    progress_span=90
):
    """Perform video merging in background thread."""
    if folder_modes is None:
        folder_modes = ['random'] * len(folder_videos)

    outputs = []
    errors = []

    for i in range(num_outputs):
        if is_job_cancelled(job_id):
            break
        try:
            target_job_id = progress_job_id or job_id
            if progress_prefix:
                merge_progress[target_job_id]['message'] = f'{progress_prefix}: {i+1}/{num_outputs}'
            else:
                merge_progress[target_job_id]['message'] = f'Đang xử lý video {i+1}/{num_outputs}...'
            merge_progress[target_job_id]['progress'] = int(progress_start + ((i / max(num_outputs, 1)) * progress_span))

            # Pick video from each folder based on mode
            selected = []
            for fi, folder_vids in enumerate(folder_videos):
                mode = folder_modes[fi] if fi < len(folder_modes) else 'random'
                if mode == 'sequential':
                    # Take video in order, cycling if needed
                    idx = i % len(folder_vids)
                    chosen = folder_vids[idx]
                else:
                    # Random pick
                    chosen = random.choice(folder_vids)
                selected.append(chosen)

            # Build output path
            suffix = f'_{i+1}' if num_outputs > 1 else ''
            out_file = out_dir / f'{output_name}{suffix}.mp4'
            counter = 1
            while out_file.exists():
                out_file = out_dir / f'{output_name}{suffix}_{counter}.mp4'
                counter += 1

            # Lấy độ phân giải chuẩn từ video đầu tiên (hoặc mặc định 1280x720)
            resolution = '1280x720'
            if selected:
                ffprobe = str(ffmpeg).replace('ffmpeg.exe', 'ffprobe.exe').replace('ffmpeg', 'ffprobe')
                if not os.path.exists(ffprobe):
                    ffprobe = 'ffprobe'
                probe = subprocess.run(
                    [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                     '-show_entries', 'stream=width,height',
                     '-of', 'csv=s=x:p=0', str(selected[0])],
                    capture_output=True, timeout=10, **text_subprocess_kwargs()
                )
                res = probe.stdout.strip()
                if res and 'x' in res:
                    resolution = res

            cover_jpg = None
            if use_thumbnail and selected and not use_fade:
                last_video = selected[-1]  # Video từ thư mục CUỐI cùng
                cover_jpg = out_dir / f'_cover_{job_id}_{i}.jpg'
                cmd_frame = [
                    ffmpeg, '-y',
                    '-ss', '0',
                    '-i', str(last_video),
                    '-vframes', '1',
                    str(cover_jpg)
                ]
                subprocess.run(cmd_frame, capture_output=True, timeout=30)
                if not (cover_jpg.exists() and cover_jpg.stat().st_size > 0):
                    errors.append("Thumbnail Error: Không tạo được cover.jpg từ video cuối")
                    cover_jpg = None

            # === Xây dựng lệnh filter_complex ===
            inputs = []
            if cover_jpg:
                inputs.extend(['-loop', '1', '-t', '0.5', '-i', str(cover_jpg)])
                inputs.extend(['-f', 'lavfi', '-t', '0.5', '-i', 'aevalsrc=0'])
            
            for vid in selected:
                inputs.extend(['-i', str(vid)])

            w, h = resolution.split('x')
            filter_complex = ""

            if use_fade and len(selected) >= 2:
                # === FADE TRANSITION MODE (fade-to-black) ===
                # Each clip fades out to black at the end, next clip fades in from black.
                # NO content is lost — full duration of each clip is preserved.

                # Find ffprobe path
                ffprobe = str(ffmpeg).replace('ffmpeg.exe', 'ffprobe.exe').replace('ffmpeg', 'ffprobe')
                if not shutil.which(ffprobe) and not os.path.exists(ffprobe):
                    ffprobe = 'ffprobe'

                # Get durations of all selected videos
                durations = []
                for vid in selected:
                    dur = get_video_duration(vid, ffprobe)
                    durations.append(dur if dur > 0 else 1.0)

                # Adjust fade_duration if any video is too short
                min_dur = min(durations)
                actual_fade = min(fade_duration, max(0.3, min_dur * 0.4))

                # Scale, apply fade-in/fade-out, and prepare all streams
                for idx in range(len(selected)):
                    # Video filters: scale + optional fade-in + optional fade-out
                    v_filters = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30"

                    # Fade in for all except the first clip
                    if idx > 0:
                        v_filters += f",fade=t=in:st=0:d={actual_fade:.3f}"

                    # Fade out for all except the last clip
                    if idx < len(selected) - 1:
                        fade_start = max(0.1, durations[idx] - actual_fade)
                        v_filters += f",fade=t=out:st={fade_start:.3f}:d={actual_fade:.3f}"

                    filter_complex += f"[{idx}:v]{v_filters}[v{idx}];\n"

                    # Audio: only format (no fade — audio transitions smoothly via concat)
                    filter_complex += f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo[a{idx}];\n"

                # Concat all streams — NO time lost, each clip plays fully
                concat_inputs = ""
                for idx in range(len(selected)):
                    concat_inputs += f"[v{idx}][a{idx}]"

                filter_complex += f"{concat_inputs}concat=n={len(selected)}:v=1:a=1[outv][outa]"
            else:
                # === CONCAT MODE (no fade, existing logic) ===
                concat_inputs = ""

                if cover_jpg:
                    filter_complex += f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[v0];\n"
                    filter_complex += f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo[a0];\n"
                    concat_inputs += "[v0][a0]"
                    vid_start_idx = 2
                else:
                    vid_start_idx = 0

                for idx, vid in enumerate(selected):
                    v_in = vid_start_idx + idx
                    a_in = vid_start_idx + idx
                    v_out = f"v{idx + (1 if cover_jpg else 0)}"
                    a_out = f"a{idx + (1 if cover_jpg else 0)}"

                    # Scale video, pad black bars if needed to match aspect ratio, fix framerate
                    filter_complex += f"[{v_in}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[{v_out}];\n"
                    # Fix audio to standard rate
                    filter_complex += f"[{a_in}:a]aformat=sample_rates=44100:channel_layouts=stereo[{a_out}];\n"
                    concat_inputs += f"[{v_out}][{a_out}]"

                num_segments = len(selected) + (1 if cover_jpg else 0)
                filter_complex += f"{concat_inputs}concat=n={num_segments}:v=1:a=1[outv][outa]"

            encoder = get_video_encoder(ffmpeg)
            base_cmd = [
                ffmpeg, '-y'
            ] + inputs + [
                '-filter_complex', filter_complex,
                '-map', '[outv]', '-map', '[outa]',
            ]
            cmd = base_cmd + encoder['args'] + [
                '-c:a', 'aac',
                str(out_file)
            ]

            result = run_cancellable_process(cmd, job_id, timeout=600)

            if (
                not is_job_cancelled(job_id)
                and result.returncode != 0
                and encoder['name'] != 'libx264'
            ):
                try:
                    if out_file.exists():
                        os.unlink(str(out_file))
                except Exception:
                    pass
                cpu_encoder = get_cpu_encoder()
                fallback_cmd = base_cmd + cpu_encoder['args'] + [
                    '-c:a', 'aac',
                    str(out_file)
                ]
                fallback_result = run_cancellable_process(fallback_cmd, job_id, timeout=600)
                if fallback_result.returncode == 0:
                    errors.append(f'Video {i+1}: GPU encoder {encoder["name"]} lỗi, đã tự chuyển sang CPU libx264.')
                    result = fallback_result

            # Dọn ảnh tạm
            try:
                if cover_jpg and cover_jpg.exists():
                    os.unlink(str(cover_jpg))
            except Exception:
                pass

            if is_job_cancelled(job_id):
                try:
                    if out_file.exists():
                        os.unlink(str(out_file))
                except Exception:
                    pass
                break

            if result.returncode == 0 and out_file.exists():
                outputs.append({
                    'file': str(out_file),
                    'name': out_file.name,
                    'selected': [Path(v).name for v in selected]
                })
            else:
                errors.append(f'Video {i+1}: {result.stderr[-300:] if result.stderr else "Lỗi FFmpeg không xác định"}')

        except Exception as e:
            errors.append(f'Video {i+1}: {str(e)}')

    if is_job_cancelled(job_id):
        merge_progress[job_id]['status'] = 'cancelled'
        merge_progress[job_id]['message'] = f'Đã dừng. Đã tạo {len(outputs)} video trước khi dừng.'
    else:
        merge_progress[job_id]['status'] = 'done'
        merge_progress[job_id]['message'] = f'Hoàn thành! Đã tạo {len(outputs)} video.'
    merge_progress[job_id]['progress'] = 100
    merge_progress[job_id]['outputs'] = outputs
    merge_progress[job_id]['errors'] = errors


def do_multi_merge(job_id, merge_tasks, ffmpeg, use_thumbnail, folder_modes=None, use_fade=False, fade_type='fade', fade_duration=1.0):
    """Run the old single merger once per matching child folder."""
    outputs = []
    errors = []
    total = len(merge_tasks)

    for task_index, task in enumerate(merge_tasks):
        if is_job_cancelled(job_id):
            break
        folder_name = task['folder_name']
        out_dir = task['out_dir']
        out_dir.mkdir(parents=True, exist_ok=True)

        merge_progress[job_id]['message'] = f'Đang xử lý thư mục {task_index + 1}/{total}: {folder_name}'
        merge_progress[job_id]['progress'] = int((task_index / max(total, 1)) * 95)

        temp_job_id = f'{job_id}_sub_{task_index}'
        merge_progress[temp_job_id] = {
            'status': 'running',
            'progress': 0,
            'message': '',
            'outputs': [],
            'errors': []
        }
        merge_cancel_flags[temp_job_id] = False

        do_merge(
            temp_job_id,
            task['folder_videos'],
            task['output_name'],
            task['num_outputs'],
            ffmpeg,
            out_dir,
            use_thumbnail,
            folder_modes,
            use_fade,
            fade_type,
            fade_duration,
            progress_job_id=job_id,
            progress_prefix=f'Đang xử lý thư mục {task_index + 1}/{total}: {folder_name}',
            progress_start=(task_index / max(total, 1)) * 95,
            progress_span=95 / max(total, 1)
        )

        sub_result = merge_progress.get(temp_job_id, {})
        for out in sub_result.get('outputs', []):
            out['folder'] = folder_name
            outputs.append(out)
        for err in sub_result.get('errors', []):
            errors.append(f'{folder_name}: {err}')
        merge_progress.pop(temp_job_id, None)
        merge_cancel_flags.pop(temp_job_id, None)

        if is_job_cancelled(job_id):
            break

    merge_progress[job_id]['status'] = 'cancelled' if is_job_cancelled(job_id) else 'done'
    merge_progress[job_id]['progress'] = 100
    if is_job_cancelled(job_id):
        merge_progress[job_id]['message'] = f'Đã dừng. Đã tạo {len(outputs)} video trước khi dừng.'
    else:
        merge_progress[job_id]['message'] = f'Hoàn thành! Đã xử lý {total} thư mục con, tạo {len(outputs)} video.'
    merge_progress[job_id]['outputs'] = outputs
    merge_progress[job_id]['errors'] = errors


@app.route('/api/progress/<job_id>')
def get_progress(job_id):
    progress = merge_progress.get(job_id, {'status': 'not_found'})
    return jsonify(progress)


@app.route('/api/stop/<job_id>', methods=['POST'])
def stop_merge(job_id):
    progress = merge_progress.get(job_id)
    if not progress:
        return jsonify({'success': False, 'error': 'Không tìm thấy job!'})
    if progress.get('status') != 'running':
        return jsonify({'success': True, 'status': progress.get('status')})

    merge_cancel_flags[job_id] = True
    progress['message'] = 'Đang dừng...'
    return jsonify({'success': True, 'status': 'stopping'})


@app.route('/api/open-output')
def open_output():
    """Open the current output folder in Explorer."""
    try:
        os.startfile(str(current_output_dir))
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/download/<filename>')
def download_file(filename):
    return send_from_directory(str(current_output_dir), filename, as_attachment=True)


@app.route('/api/output-path')
def get_output_path():
    return jsonify({'path': str(current_output_dir)})


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    print("=" * 50)
    print("[Video Merger Tool] Dang chay...")
    print(f"[Output] {OUTPUT_DIR}")
    print("[Web] http://localhost:5000")
    print("=" * 50)

    # Auto open browser
    import webbrowser
    threading.Timer(1.5, lambda: webbrowser.open('http://localhost:5000')).start()

    app.run(debug=False, port=5000, host='0.0.0.0')
