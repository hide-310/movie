/** ABEMA の高画質 HLS が、鍵なしで再生できる形式か確認する。 */
export function inspectABEMAPlaylist(playlist: string): 'clear' | 'protected' | 'invalid' {
    const lines = playlist.split(/\r?\n/).map((line) => line.trim());
    if (lines[0] !== '#EXTM3U') return 'invalid';
    // 番組や CM の切り替わりで鍵が必要になったときは、プレイリストをプレイヤーに渡さない。
    const protectedPlaylist = lines.some((line) =>
        line.startsWith('#EXT-X-SESSION-KEY:') ||
        (line.startsWith('#EXT-X-KEY:') && line !== '#EXT-X-KEY:METHOD=NONE'));
    return protectedPlaylist ? 'protected' : 'clear';
}
