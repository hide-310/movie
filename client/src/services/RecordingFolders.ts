import APIClient from '@/services/APIClient';

export interface RecordingRoot {
    id: number;
    name: string;
}

export interface RecordingEntry {
    name: string;
    type: 'folder' | 'video';
    video_id: number | null;
}

const MAX_CACHED_FOLDERS = 40;
const cachedFolders = new Map<string, RecordingEntry[]>();
let cachedRoots: RecordingRoot[] | undefined;

function folderKey(root: number, path: string): string {
    return `${root}:${path}`;
}

export function getCachedRecordingRoots(): RecordingRoot[] | undefined {
    return cachedRoots;
}

export function getCachedRecordingFolder(root: number, path: string): RecordingEntry[] | undefined {
    const key = folderKey(root, path);
    const snapshot = cachedFolders.get(key);
    if (snapshot) {
        cachedFolders.delete(key);
        cachedFolders.set(key, snapshot);
    }
    return snapshot;
}

export async function fetchRecordingRoots(signal: AbortSignal): Promise<RecordingRoot[] | null> {
    const response = await APIClient.get<RecordingRoot[]>('/recording-folders', { signal });
    if (response.type === 'error' || signal.aborted) return null;
    cachedRoots = response.data;
    return response.data;
}

export async function fetchRecordingFolder(root: number, path: string, signal: AbortSignal): Promise<RecordingEntry[] | null> {
    const response = await APIClient.get<RecordingEntry[]>(`/recording-folders/${root}`, { params: { path }, signal });
    if (response.type === 'error' || signal.aborted) return null;
    const key = folderKey(root, path);
    cachedFolders.delete(key);
    cachedFolders.set(key, response.data);
    if (cachedFolders.size > MAX_CACHED_FOLDERS) {
        const oldest = cachedFolders.keys().next().value;
        if (oldest !== undefined) cachedFolders.delete(oldest);
    }
    return response.data;
}
