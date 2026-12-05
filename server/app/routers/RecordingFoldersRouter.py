import asyncio
import math
import os
import re
from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path
from stat import S_ISREG
from subprocess import CalledProcessError
from typing import Annotated, Literal, cast

import anyio
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.types import Send

from app import logging
from app.config import Config
from app.constants import LIBRARY_PATH, QUALITY
from app.metadata.RecordedScanTask import RecordedScanTask
from app.models.RecordedVideo import RecordedVideo
from app.utils.DisconnectAwareFileResponse import DisconnectAwareFileResponse


router = APIRouter(prefix='/api/recording-folders', tags=['Videos'])
prepare_lock = asyncio.Lock()
conversion_streams = asyncio.Semaphore(2)
PLAYBACK_INPUT_FORMATS = {
    '.mp4': 'mov', '.mkv': 'matroska',
    '.ts': 'mpegts', '.m2t': 'mpegts', '.m2ts': 'mpegts', '.mts': 'mpegts',
}
FolderPlaybackQuality = Literal['240p', '360p']


class FolderConversionResponse(StreamingResponse):
    async def stream_response(self, send: Send) -> None:
        # 画質変更で直前の FFmpeg が終了するまで、短時間だけ空きを待つ。
        with anyio.move_on_after(3) as wait_scope:
            await conversion_streams.acquire()
        if wait_scope.cancelled_caught:
            await send({'type': 'http.response.start', 'status': status.HTTP_503_SERVICE_UNAVAILABLE, 'headers': []})
            await send({'type': 'http.response.body', 'body': b''})
            return

        try:
            # send() 中に切断されてもジェネレーターを閉じ、FFmpeg が終了してから枠を解放する。
            async with aclosing(cast(AsyncGenerator[bytes, None], self.body_iterator)):
                await super().stream_response(send)
        finally:
            conversion_streams.release()


class RecordingFolderRoot(BaseModel):
    id: int
    name: str


class RecordingFolderEntry(BaseModel):
    name: str
    type: Literal['folder', 'video']
    video_id: int | None = None


class PreparedRecording(BaseModel):
    video_id: int


class RecordingPlaybackDuration(BaseModel):
    duration: float


def IsExcluded(path: Path, excluded_paths: list[str]) -> bool:
    normalized_path = os.path.normcase(str(path)).replace('\\', '/')
    return any(
        normalized_path.startswith(os.path.normcase(pattern).replace('\\', '/'))
        for pattern in excluded_paths if pattern.strip()
    )


def ResolveRecordingPath(root: Path, relative_path: str, excluded_paths: list[str]) -> tuple[Path, Path]:
    parts = relative_path.split('/') if relative_path else []
    if any(part in ('', '.', '..') or any(char in part for char in ('\\', ':', '\x00')) for part in parts):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, 'Invalid recording path.')
    original = root.joinpath(*parts)
    try:
        resolved_root = root.resolve(strict=True)
        resolved = original.resolve(strict=True)
    except FileNotFoundError as ex:
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Recording path not found.') from ex
    except (OSError, RuntimeError) as ex:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, 'Recording folder is unavailable.') from ex
    # ディレクトリジャンクションやシンボリックリンクを経由しても、設定したルートの外には出さない。
    if (not resolved.is_relative_to(resolved_root) or
        IsExcluded(original, excluded_paths) or IsExcluded(resolved, excluded_paths)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Recording path not found.')
    return original, resolved


def ReadRecordingFolder(
    root: Path,
    relative_path: str,
    excluded_paths: list[str],
) -> tuple[Path, Path, list[RecordingFolderEntry]]:
    original, resolved = ResolveRecordingPath(root, relative_path, excluded_paths)
    entries: list[RecordingFolderEntry] = []
    try:
        # 現在の階層だけを読み、サブフォルダの走査や録画ファイルの解析は行わない。
        with os.scandir(resolved) as files:
            for entry in files:
                if (entry.name.startswith('._') or
                    IsExcluded(original / entry.name, excluded_paths) or IsExcluded(resolved / entry.name, excluded_paths)):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    entries.append(RecordingFolderEntry(name=entry.name, type='folder'))
                elif (Path(entry.name).suffix.lower() in PLAYBACK_INPUT_FORMATS and
                      entry.is_file(follow_symlinks=False)):
                    entries.append(RecordingFolderEntry(name=entry.name, type='video'))
    except NotADirectoryError as ex:
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Recording folder not found.') from ex
    except OSError as ex:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, 'Recording folder is unavailable.') from ex

    entries.sort(key=lambda entry: (
        entry.type != 'folder',
        tuple(int(part) if index % 2 else part for index, part in enumerate(re.split(r'([0-9]+)', entry.name.casefold()))),
    ))
    return original, resolved, entries


def GetRecordingRoot(root_id: int) -> Path:
    roots = Config().video.recorded_folders
    if not 0 <= root_id < len(roots):
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Recording folder not found.')
    return roots[root_id]


@router.get('', response_model=list[RecordingFolderRoot])
async def RecordingFolderRootsAPI() -> list[RecordingFolderRoot]:
    """
    設定に登録されている録画フォルダを返す。

    Returns:
        list[RecordingFolderRoot]: 設定された保存先の一覧
    """

    return [RecordingFolderRoot(id=index, name=str(folder)) for index, folder in enumerate(Config().video.recorded_folders)]


@router.get('/{root_id}', response_model=list[RecordingFolderEntry])
async def RecordingFolderAPI(
    root_id: int,
    path: Annotated[str, Query(max_length=4096)] = '',
) -> list[RecordingFolderEntry]:
    """
    一階層分のフォルダと録画ファイル、および解析済み録画の再生 ID を返す。

    Args:
        root_id (int): 設定された録画フォルダの番号
        path (str): その録画フォルダからの相対パス

    Returns:
        list[RecordingFolderEntry]: 現在の階層にあるフォルダと録画ファイル
    """

    original, resolved, entries = await anyio.to_thread.run_sync(
        ReadRecordingFolder, GetRecordingRoot(root_id), path, Config().video.exclude_scan_paths,
        abandon_on_cancel=True,
    )
    paths = {
        str(folder / entry.name): entry
        for folder in (original, resolved) for entry in entries if entry.type == 'video'
    }
    candidates = list(paths)
    # ファイルパスの既存インデックスを使い、開いているフォルダの再生 ID だけを取得する。
    for start in range(0, len(candidates), 400):
        records = await RecordedVideo.filter(
            file_path__in=candidates[start:start + 400],
            status__in=['Recorded', 'Recording'],
        ).values_list('file_path', 'recorded_program_id')
        for file_path, video_id in records:
            paths[file_path].video_id = video_id
    return entries


async def ResolvePlaybackFile(root_id: int, path: str) -> tuple[Path, Path, str, os.stat_result]:
    original, resolved = await anyio.to_thread.run_sync(
        ResolveRecordingPath, GetRecordingRoot(root_id), path, Config().video.exclude_scan_paths,
        abandon_on_cancel=True,
    )
    input_format = PLAYBACK_INPUT_FORMATS.get(resolved.suffix.lower())
    if input_format is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, 'Unsupported playback file type.')
    try:
        file_stat = await anyio.Path(resolved).stat()
    except (FileNotFoundError, NotADirectoryError) as ex:
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Recording file not found.') from ex
    except OSError as ex:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, 'Recording file is unavailable.') from ex
    if not S_ISREG(file_stat.st_mode):
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Recording file not found.')
    return original, resolved, input_format, file_stat


@router.get('/{root_id}/duration', response_model=RecordingPlaybackDuration)
async def RecordingFolderDurationAPI(
    root_id: int, path: Annotated[str, Query(min_length=1, max_length=4096)],
) -> RecordingPlaybackDuration:
    """選択されたファイルの長さだけを取得する。"""
    original, resolved, input_format, file_stat = await ResolvePlaybackFile(root_id, path)
    probe_options: list[str] = []
    if input_format == 'mpegts':
        # 登録済みの TS はファイルの前後を読み直さず、同じサイズの録画に保存された長さを使う。
        durations = await RecordedVideo.filter(
            file_path__in=[str(original), str(resolved)], file_size=file_stat.st_size, status='Recorded',
        ).limit(1).values_list('duration', flat=True)
        if durations and math.isfinite(durations[0]) and durations[0] > 0:
            return RecordingPlaybackDuration(duration=durations[0])
        probe_options = ['-probesize', '1000000', '-analyzeduration', '1000000', '-duration_probesize', '1000000']
    try:
        with anyio.fail_after(8):
            process = await anyio.run_process([
                LIBRARY_PATH['FFprobe'], '-v', 'error', '-protocol_whitelist', 'file', '-f', input_format, *probe_options,
                '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', str(resolved),
            ])
        duration = float(process.stdout.strip())
    except TimeoutError as ex:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, 'Reading playback duration timed out.') from ex
    except (CalledProcessError, ValueError) as ex:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, 'Playback duration is unavailable.') from ex
    if not math.isfinite(duration) or duration <= 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, 'Playback duration is unavailable.')
    return RecordingPlaybackDuration(duration=duration)


@router.get('/{root_id}/play', response_class=DisconnectAwareFileResponse, response_model=None)
async def RecordingFolderPlayAPI(
    root_id: int,
    path: Annotated[str, Query(min_length=1, max_length=4096)],
    compatible_audio: bool = False,
    compatible_video: bool = False,
    quality: FolderPlaybackQuality | None = None,
    start: Annotated[float, Query(ge=0, allow_inf_nan=False)] = 0,
    direct: bool = False,
) -> DisconnectAwareFileResponse | StreamingResponse:
    """MP4、MKV、TS を録画メタデータの解析・登録なしでブラウザに配信する。"""
    _, resolved, input_format, file_stat = await ResolvePlaybackFile(root_id, path)
    can_send_original = input_format == 'mov' or (input_format == 'matroska' and direct)
    if not can_send_original or compatible_audio or compatible_video or quality is not None:
        return FolderConversionResponse(
            StreamAsMP4(resolved, input_format, compatible_video, quality, start), media_type='video/mp4',
            headers={'Cache-Control': 'no-store'},
        )
    media_type = 'video/x-matroska' if input_format == 'matroska' else 'video/mp4'
    return DisconnectAwareFileResponse(path=resolved, media_type=media_type, stat_result=file_stat)


async def StreamAsMP4(
    file_path: Path, input_format: str, compatible_video: bool, quality: FolderPlaybackQuality | None, start: float = 0,
) -> AsyncGenerator[bytes, None]:
    """音声を AAC に変換し、画質指定または映像互換モードでは H.264 に変換する。"""
    video_options = ['-c:v', 'copy']
    audio_options = ['-c:a', 'aac', '-ac', '2']
    if compatible_video or quality is not None:
        video_options = ['-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p']
    if quality is not None:
        profile = QUALITY[quality]
        video_filter = f'scale=-2:{profile.height}'
        if input_format == 'mpegts':
            video_filter = f'yadif=deint=interlaced,{video_filter}'
        video_options.extend([
            '-vf', video_filter,
            '-b:v', profile.video_bitrate, '-maxrate', profile.video_bitrate_max, '-bufsize', profile.video_bitrate_max,
            '-force_key_frames', 'expr:gte(t,n_forced*2)',
        ])
        audio_options.extend(['-b:a', profile.audio_bitrate])
    seek_options = ['-ss', f'{start:.3f}'] if start > 0 else []
    process = await asyncio.create_subprocess_exec(
        LIBRARY_PATH['FFmpeg'], '-nostdin', '-hide_banner', '-loglevel', 'error',
        '-protocol_whitelist', 'file,pipe', '-f', input_format, *seek_options, '-i', str(file_path),
        '-map', '0:V:0', '-map', '0:a:0?', '-map_chapters', '-1', *video_options, *audio_options,
        '-movflags', '+frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1',
        stdout=asyncio.subprocess.PIPE,
    )
    assert process.stdout is not None
    try:
        while chunk := await process.stdout.read(64 * 1024):
            yield chunk
        if await process.wait() != 0:
            logging.warning(f'{file_path}: FFmpeg failed during folder playback (exit code {process.returncode}).')
    finally:
        with anyio.CancelScope(shield=True):
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.communicate()


@router.post('/{root_id}/prepare', response_model=PreparedRecording)
async def RecordingFolderPrepareAPI(
    root_id: int,
    path: Annotated[str, Query(min_length=1, max_length=4096)],
) -> PreparedRecording:
    """
    選ばれた録画だけを解析し、サムネイルの完了を待たずに再生 ID を返す。

    Args:
        root_id (int): 設定された録画フォルダの番号
        path (str): 選択した録画ファイルの相対パス

    Returns:
        PreparedRecording: 解析済みの録画番組 ID
    """

    _, resolved = await anyio.to_thread.run_sync(
        ResolveRecordingPath, GetRecordingRoot(root_id), path, Config().video.exclude_scan_paths,
        abandon_on_cancel=True,
    )
    file_path = anyio.Path(resolved)
    if file_path.suffix.lower() not in RecordedScanTask.SCAN_TARGET_EXTENSIONS or not await file_path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'Recording file not found.')
    if prepare_lock.locked():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, 'Another recording is being prepared.')
    async with prepare_lock:
        await RecordedScanTask().processRecordedFile(file_path)
        rows = await RecordedVideo.filter(
            file_path=str(resolved), status__in=['Recorded', 'Recording'],
        ).limit(1).values('recorded_program_id')
    if not rows:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, 'This recording could not be analyzed.')
    return PreparedRecording(video_id=rows[0]['recorded_program_id'])
