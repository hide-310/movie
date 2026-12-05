import { dayjs } from '@/utils';

const ABEMA_PROGRAM_GUIDE_URL = 'https://raw.githubusercontent.com/dbghelp/Abema-TV-EPG/refs/heads/main/abema.xml';

interface ABEMAProgram {
    channelId: string;
    title: string;
    startsAt: number;
    endsAt: number;
}

function parseXMLTVTime(value: string | null): number {
    const parts = value?.match(/^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})\s+([+-]\d{2})(\d{2})$/);
    if (!parts) return NaN;
    const [, year, month, day, hour, minute, second, offsetHour, offsetMinute] = parts;
    return dayjs(`${year}-${month}-${day}T${hour}:${minute}:${second}${offsetHour}:${offsetMinute}`).valueOf();
}

/** 公開番組表を取得し、ABEMA のチャンネル ID と番組の放送時間を読み取る。 */
export async function loadABEMAProgramGuide(signal: AbortSignal): Promise<ABEMAProgram[]> {
    const response = await fetch(ABEMA_PROGRAM_GUIDE_URL, { signal });
    if (!response.ok) throw new Error(`ABEMA program guide: HTTP ${response.status}`);
    const xml = new DOMParser().parseFromString(await response.text(), 'text/xml');
    if (xml.documentElement.localName !== 'tv') throw new Error('Invalid ABEMA program guide');

    const programs: ABEMAProgram[] = [];
    for (const entry of xml.querySelectorAll('programme')) {
        const channelId = entry.getAttribute('channel');
        const title = entry.querySelector('title')?.textContent?.trim();
        const startsAt = parseXMLTVTime(entry.getAttribute('start'));
        const endsAt = parseXMLTVTime(entry.getAttribute('stop'));
        if (channelId && title && startsAt < endsAt) programs.push({ channelId, title, startsAt, endsAt });
    }
    return programs;
}

/** 現在放送中の番組名をチャンネル ID ごとに返す。 */
export function currentABEMAProgramTitles(programs: ABEMAProgram[], now: number): Map<string, string> {
    const titles = new Map<string, string>();
    for (const program of programs) {
        if (program.startsAt <= now && now < program.endsAt) titles.set(program.channelId, program.title);
    }
    return titles;
}
