import asyncio
import re
from collections.abc import AsyncIterator

import httpx
from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Path, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.constants import HTTPX_CLIENT, LIBRARY_PATH


router = APIRouter(prefix='/api/live-services', tags=['Live Services'])
ABEMA_PREVIEW_PLAYLIST_URL = 'https://raw.githubusercontent.com/dbghelp/Abema-TV/refs/heads/main/preview.m3u8'
ABEMA_PREVIEW_URL = re.compile(r'https://ds-linear-abematv\.akamaized\.net/preview/channel/([a-z0-9-]+)/playlist\.m3u8')
ABEMA_PREVIEW_STREAMS = asyncio.Semaphore(4)


class LiveServiceChannel(BaseModel):
    id: str
    name: str


async def GetABEMAPreviewChannels() -> dict[str, LiveServiceChannel]:
    """
    公開プレビュー M3U からチャンネル名と ID を取得する。

    Returns:
        dict[str, LiveServiceChannel]: チャンネル ID をキーとするチャンネル一覧
    """

    try:
        async with HTTPX_CLIENT() as client:
            upstream = await client.get(ABEMA_PREVIEW_PLAYLIST_URL, timeout=8.0)
            upstream.raise_for_status()
    except httpx.HTTPError as ex:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='Could not load the ABEMA preview playlist.',
        ) from ex

    channels: dict[str, LiveServiceChannel] = {}
    name = ''
    for raw_line in upstream.text.splitlines():
        line = raw_line.strip()
        if line.startswith('#EXTINF:'):
            name = line.partition(',')[2].strip()
        elif line and not line.startswith('#'):
            # プレイリストからは固定の CDN とパス形式に合う公開プレビューだけを受け付ける。
            match = ABEMA_PREVIEW_URL.fullmatch(line)
            if match and name:
                channel_id = match[1]
                channels[channel_id] = LiveServiceChannel(id=channel_id, name=name)
            name = ''
    if not channels:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='The ABEMA preview playlist contained no playable channels.',
        )
    return channels


@router.get('/abema/channels', response_model=list[LiveServiceChannel])
async def ABEMAChannelsAPI(response: Response) -> list[LiveServiceChannel]:
    """
    ABEMA のプレビューチャンネル一覧を返す。

    Args:
        response (Response): キャッシュ制御ヘッダーを設定するレスポンス

    Returns:
        list[LiveServiceChannel]: ABEMA のプレビューチャンネル一覧
    """

    channels = await GetABEMAPreviewChannels()
    # タブを開き直したときの連続リクエストを抑えつつ、一覧の変更を反映する。
    response.headers['Cache-Control'] = 'public, max-age=60'
    return list(channels.values())


@router.get('/abema/channels/{channel_id}/mpegts', response_class=StreamingResponse)
async def ABEMAPreviewStreamAPI(
    channel_id: str = Path(pattern=r'^[a-z0-9-]+$', max_length=64),
) -> StreamingResponse:
    """
    公開 HLS プレビューの映像と音声を MPEG-TS として配信する。

    Args:
        channel_id (str): ABEMA チャンネル ID

    Returns:
        StreamingResponse: 再エンコードしていないプレビュー映像と音声
    """

    if channel_id not in await GetABEMAPreviewChannels():
        raise HTTPException(status.HTTP_404_NOT_FOUND, 'ABEMA preview channel not found.')
    source_url = f'https://ds-linear-abematv.akamaized.net/preview/channel/{channel_id}/playlist.m3u8'

    async def GeneratePreviewStream() -> AsyncIterator[bytes]:
        # 視聴ごとに FFmpeg を起動するため、プロセス数を制限し、切断時に必ず終了させる。
        async with ABEMA_PREVIEW_STREAMS:
            process = await asyncio.create_subprocess_exec(
                LIBRARY_PATH['FFmpeg'],
                '-nostdin', '-hide_banner', '-loglevel', 'error',
                '-rw_timeout', '8000000',
                '-protocol_whitelist', 'https,tls,tcp,crypto',
                '-i', source_url,
                '-sn', '-dn', '-c', 'copy',
                '-f', 'mpegts', 'pipe:1',
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            assert process.stdout is not None
            try:
                while chunk := await process.stdout.read(32 * 1024):
                    yield chunk
            finally:
                # 切断によるキャンセル中でも FFmpeg の終了処理を待つ。
                with CancelScope(shield=True):
                    if process.returncode is None:
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                    await process.communicate()

    if ABEMA_PREVIEW_STREAMS.locked():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, 'Too many ABEMA preview streams.')
    return StreamingResponse(
        GeneratePreviewStream(),
        media_type='video/mp2t',
        headers={'Cache-Control': 'no-store'},
    )
