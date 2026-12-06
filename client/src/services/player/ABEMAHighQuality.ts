const ABEMA_HQ_PLAYLIST_URL =
  'https://raw.githubusercontent.com/dbghelp/Abema-TV/refs/heads/main/abema.m3u8';

export interface ABEMAHighQualityChannel {
  id: string;
  name: string;
  mpdUrl: string;
  clearkeys: Record<string, string>;
}

/** Kodi用の鍵形式を、ブラウザ用の形式に変換する */
function toBase64Url(b64: string): string {
  return b64.replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

interface JwkKey {
  kty: string;
  k: string;
  kid: string;
}

/** 高画質チャンネル一覧（URLと鍵）を取得する */
export async function loadABEMAHighQualityChannels(
  signal?: AbortSignal,
): Promise<Map<string, ABEMAHighQualityChannel>> {
  const res = await fetch(ABEMA_HQ_PLAYLIST_URL, { signal });
  if (!res.ok) throw new Error(`ABEMA HQ playlist: HTTP ${res.status}`);

  const text = await res.text();
  const lines = text.split(/\r?\n/);
  const result = new Map<string, ABEMAHighQualityChannel>();

  let name = '';
  let licenseJson = '';

  for (const raw of lines) {
    const line = raw.trim();

    if (line.startsWith('#EXTINF:')) {
      name = line.split(',').slice(1).join(',').trim();
      licenseJson = '';
      continue;
    }

    if (line.startsWith('#KODIPROP:inputstream.adaptive.license_key=')) {
      licenseJson = line.slice('#KODIPROP:inputstream.adaptive.license_key='.length);
      continue;
    }

    if (line && !line.startsWith('#') && line.includes('manifest.mpd')) {
      const m = line.match(/\/channel\/([a-z0-9-]+)\/manifest\.mpd/);
      if (!m || !name) {
        name = '';
        licenseJson = '';
        continue;
      }

      const id = m[1];
      const clearkeys: Record<string, string> = {};

      if (licenseJson) {
        try {
          const parsed = JSON.parse(licenseJson) as { keys?: JwkKey[] };
          for (const key of parsed.keys ?? []) {
            if (key.k && key.kid) {
              clearkeys[toBase64Url(key.kid)] = toBase64Url(key.k);
            }
          }
        } catch {
          // 鍵の読み取りに失敗しても、あとで240pに落とす
        }
      }

      result.set(id, {
        id,
        name,
        mpdUrl: line,
        clearkeys,
      });

      name = '';
      licenseJson = '';
    }
  }

  return result;
}