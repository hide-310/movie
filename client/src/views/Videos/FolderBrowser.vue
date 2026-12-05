<template>
    <div class="route-container">
        <HeaderBar />
        <main>
            <Navigation />
            <div class="recording-folders">
                <SPHeaderBar />
                <div class="recording-folders__content">
                    <header class="recording-folders__header">
                        <h1>録画フォルダー</h1>
                        <div class="recording-folders__links">
                            <router-link to="/videos/search">録画を検索</router-link>
                            <router-link to="/videos/recent">最近の録画</router-link>
                            <button class="recording-folders__text-button" type="button" @click="reloadRequest++">一覧を更新</button>
                        </div>
                    </header>
                    <nav v-if="rootId !== null" class="recording-folders__path" aria-label="現在のフォルダー">
                        <router-link :to="folderLocation(null)">保存先一覧</router-link>
                        <template v-if="activeRoot">
                            <span aria-hidden="true">/</span>
                            <router-link v-if="pathParts.length" :to="folderLocation(rootId)">{{activeRoot.name}}</router-link>
                            <span v-else aria-current="page">{{activeRoot.name}}</span>
                        </template>
                        <template v-for="(part, index) in pathParts" :key="index">
                            <span aria-hidden="true">/</span>
                            <router-link v-if="index < pathParts.length - 1"
                                :to="folderLocation(rootId, pathParts.slice(0, index + 1).join('/'))">{{part}}</router-link>
                            <span v-else aria-current="page">{{part}}</span>
                        </template>
                    </nav>

                    <router-link v-if="rootId !== null" class="recording-folders__back"
                        :to="folderPath ? folderLocation(rootId, pathParts.slice(0, -1).join('/')) : folderLocation(null)">
                        上の階層へ
                    </router-link>
                    <p v-if="showLoading" role="status">フォルダーを読み込んでいます…</p>
                    <p v-if="loadError" role="alert">
                        {{loadError}}
                        <button class="recording-folders__text-button" type="button" @click="reloadRequest++">再試行</button>
                    </p>
                    <template v-if="hasListing && rootId === null">
                        <p v-if="roots.length === 0">録画フォルダーが設定されていません。</p>
                        <ul v-else class="recording-folders__list">
                            <li v-for="root in roots" :key="root.id">
                                <router-link class="recording-folders__row" :to="folderLocation(root.id)">{{root.name}}</router-link>
                            </li>
                        </ul>
                    </template>
                    <template v-if="hasListing && rootId !== null">
                        <section v-if="directVideo" ref="directPlayer" class="recording-folders__player" :aria-label="directVideo.name">
                            <button class="recording-folders__text-button" type="button" @click="closeDirectPlayer">プレーヤーを閉じる</button>
                            <button v-if="!directVideo.streamed"
                                class="recording-folders__text-button ml-4" type="button"
                                @click="playFile(directVideo.name, 'original', true)">音声互換モードで再生</button>
                            <div class="recording-folders__qualities" role="group" aria-label="映像の画質">
                                <button v-for="option in PLAYBACK_QUALITIES" :key="option.value" type="button"
                                    :aria-pressed="directVideo.quality === option.value"
                                    @click="setPlaybackQuality(option.value)">{{option.label}}</button>
                            </div>
                            <p v-if="directVideo.fallbackFromOriginal" role="status">映像変換なしで再生できなかったため、360pで再試行しました。</p>
                            <video :key="directVideo.requestId" ref="directMedia" :src="directVideo.url" controls autoplay playsinline
                                @error="handlePlaybackError" @loadedmetadata="resumeDirectPlayback" @timeupdate="updatePlaybackPosition"></video>
                            <label v-if="directVideo.streamed && playbackDuration > 0" class="recording-folders__seek">
                                <span>再生位置 {{formatPlaybackTime(seekPreview ?? playbackPosition)}} / {{formatPlaybackTime(playbackDuration)}}</span>
                                <input type="range" min="0" :max="playbackDuration" step="any"
                                    :value="seekPreview ?? playbackPosition"
                                    @input="seekPreview = Number(($event.target as HTMLInputElement).value)" @change="seekPlayback">
                            </label>
                            <p v-if="directVideo.failed" role="alert">このファイルをブラウザーで再生できませんでした。</p>
                        </section>
                        <p v-if="entries.length === 0">このフォルダーに録画ファイルやサブフォルダーはありません。</p>
                        <ul v-else class="recording-folders__list">
                            <li v-for="entry in entries.slice(0, visibleCount)" :key="entry.name">
                                <router-link v-if="entry.type === 'folder'" class="recording-folders__row"
                                    :to="folderLocation(rootId, childPath(entry.name))">
                                    <span>{{entry.name}}</span><small>フォルダー</small>
                                </router-link>
                                <button v-else class="recording-folders__row"
                                    type="button" @click="playFile(entry.name)">{{entry.name}}</button>
                            </li>
                        </ul>
                        <button v-if="entries.length > visibleCount" class="recording-folders__text-button" type="button"
                            @click="visibleCount += PAGE_SIZE">さらに表示</button>
                    </template>
                </div>
            </div>
        </main>
    </div>
</template>

<script setup lang="ts">

import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useRoute } from 'vue-router';

import HeaderBar from '@/components/HeaderBar.vue';
import Navigation from '@/components/Navigation.vue';
import SPHeaderBar from '@/components/SPHeaderBar.vue';
import APIClient from '@/services/APIClient';
import {
    fetchRecordingFolder, fetchRecordingRoots, getCachedRecordingFolder, getCachedRecordingRoots,
    type RecordingEntry, type RecordingRoot,
} from '@/services/RecordingFolders';
import Utils from '@/utils';

const PAGE_SIZE = 150;
const PLAYBACK_QUALITIES = [
    { value: 'original', label: '映像変換なし' },
    { value: '240p', label: '240p' },
    { value: '360p', label: '360p' },
] as const;
type PlaybackQuality = typeof PLAYBACK_QUALITIES[number]['value'];
const route = useRoute();
const roots = ref<RecordingRoot[]>([]);
const entries = ref<RecordingEntry[]>([]);
const visibleCount = ref(PAGE_SIZE);
const hasListing = ref(false);
const showLoading = ref(false);
const loadError = ref('');
const reloadRequest = ref(0);
const directPlayer = ref<HTMLElement | null>(null);
const directMedia = ref<HTMLVideoElement | null>(null);
const playbackPosition = ref(0);
const seekPreview = ref<number | null>(null);
const durationSnapshot = ref<{ key: string; seconds: number } | null>(null);
let nextPlaybackRequestId = 0;
const directVideo = ref<{
    requestId: number;
    name: string;
    url: string;
    failed: boolean;
    quality: PlaybackQuality;
    compatibleAudio: boolean;
    isMP4: boolean;
    isMKV: boolean;
    fallbackFromOriginal: boolean;
    streamed: boolean;
    start: number;
    durationKey: string;
    path: string;
} | null>(null);
const playbackDuration = computed(() =>
    durationSnapshot.value?.key === directVideo.value?.durationKey ? durationSnapshot.value?.seconds ?? 0 : 0);

const rootId = computed(() => {
    const value = route.query.root;
    return typeof value === 'string' && /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : null;
});
const folderPath = computed(() => typeof route.query.path === 'string' ? route.query.path : '');
const pathParts = computed(() => folderPath.value ? folderPath.value.split('/') : []);
const activeRoot = computed(() => roots.value.find((root) => root.id === rootId.value));

function folderLocation(root: number | null, path = '') {
    return { name: 'Videos Home', query: root === null ? {} : { root: String(root), path: path || undefined } };
}

function childPath(name: string): string {
    return folderPath.value ? `${folderPath.value}/${name}` : name;
}

function releaseDirectMedia(): void {
    const media = directMedia.value;
    if (!media) return;
    media.pause();
    media.removeAttribute('src');
    media.load();
}

function closeDirectPlayer(): void {
    releaseDirectMedia();
    directVideo.value = null;
}

async function playFile(name: string, quality?: PlaybackQuality, compatibleAudio = false,
    fallbackFromOriginal = false, start?: number): Promise<void> {
    const lowerName = name.toLowerCase();
    const isMP4 = lowerName.endsWith('.mp4');
    const isMKV = lowerName.endsWith('.mkv');
    const selectedQuality = quality ?? (/\.(ts|m2t|m2ts|mts)$/i.test(name) ? '360p' : 'original');
    const path = childPath(name);
    const durationKey = `${rootId.value}:${path}`;
    const sameFile = directVideo.value?.durationKey === durationKey;
    const startPosition = start ?? (sameFile ? playbackPosition.value : 0);
    const streamed = !(isMP4 || isMKV) || selectedQuality !== 'original' || compatibleAudio;
    const query = new URLSearchParams({ path });
    if (selectedQuality !== 'original') query.set('quality', selectedQuality);
    if (compatibleAudio) query.set('compatible_audio', 'true');
    if (isMKV && !streamed) query.set('direct', 'true');
    if (streamed && startPosition > 0) query.set('start', startPosition.toFixed(3));
    releaseDirectMedia();
    playbackPosition.value = startPosition;
    seekPreview.value = null;
    directVideo.value = {
        requestId: ++nextPlaybackRequestId,
        name, url: `${Utils.api_base_url}/recording-folders/${rootId.value}/play?${query}`,
        failed: false, quality: selectedQuality, compatibleAudio, isMP4, isMKV, fallbackFromOriginal,
        streamed, start: startPosition, durationKey, path,
    };
    await nextTick();
    directPlayer.value?.scrollIntoView({ block: 'nearest' });
}

function formatPlaybackTime(seconds: number): string {
    const wholeSeconds = Math.floor(seconds);
    const minutes = Math.floor(wholeSeconds / 60);
    const remainder = String(wholeSeconds % 60).padStart(2, '0');
    return `${minutes}:${remainder}`;
}

function resumeDirectPlayback(event: Event): void {
    const video = directVideo.value;
    const media = directMedia.value;
    if (video && !video.streamed && video.start > 0 && media && event.currentTarget === media) media.currentTime = video.start;
}

function updatePlaybackPosition(event: Event): void {
    const video = directVideo.value;
    const media = directMedia.value;
    if (!video || !media || event.currentTarget !== media || media.src !== video.url) return;
    if (video.isMKV && !video.streamed) {
        void playFile(video.name, 'original', true);
        return;
    }
    const position = (video.streamed ? video.start : 0) + media.currentTime;
    playbackPosition.value = Math.min(playbackDuration.value || position, position);
}

function seekPlayback(): void {
    const video = directVideo.value;
    if (!video || seekPreview.value === null) return;
    // ファイル末尾そのものを指定して空のストリームになるのを避ける。
    const position = Math.max(0, Math.min(seekPreview.value, playbackDuration.value - 0.5));
    void playFile(video.name, video.quality, video.compatibleAudio, video.fallbackFromOriginal, position);
}

watch(() => directVideo.value?.streamed ? directVideo.value.durationKey : null, async (key, _, onCleanup) => {
    const video = directVideo.value;
    if (!key || !video || durationSnapshot.value?.key === key) return;
    const controller = new AbortController();
    onCleanup(() => controller.abort());
    const response = await APIClient.get<{ duration: number }>(`/recording-folders/${rootId.value}/duration`, {
        params: { path: video.path }, signal: controller.signal, timeout: 10_000,
    });
    if (!controller.signal.aborted && response.type === 'success') {
        durationSnapshot.value = { key, seconds: response.data.duration };
    }
});

function handlePlaybackError(event: Event): void {
    const video = directVideo.value;
    const media = directMedia.value;
    if (!video || !media || event.currentTarget !== media || media.src !== video.url) return;
    if (!video.isMP4 && video.quality === 'original') {
        void playFile(video.name, '360p', false, true);
        return;
    }
    video.failed = true;
}

function setPlaybackQuality(quality: PlaybackQuality): void {
    const video = directVideo.value;
    if (video && video.quality !== quality) void playFile(video.name, quality, video.compatibleAudio);
}

watch([rootId, folderPath], closeDirectPlayer);
onBeforeUnmount(closeDirectPlayer);

watch([rootId, folderPath, reloadRequest], async ([root, path, reload], previous, onCleanup) => {
    const controller = new AbortController();
    loadError.value = '';
    visibleCount.value = PAGE_SIZE;
    showLoading.value = false;
    const cachedRoots = getCachedRecordingRoots();
    const cachedFolder = root === null ? undefined : getCachedRecordingFolder(root, path);
    roots.value = cachedRoots ?? [];
    entries.value = cachedFolder ?? [];
    hasListing.value = root === null ? cachedRoots !== undefined : cachedFolder !== undefined;
    const force = previous?.[2] !== undefined && reload !== previous[2];
    const refreshRoots = cachedRoots === undefined || (root === null && force);
    const refreshFolder = root !== null && (force || cachedFolder === undefined);

    // 開いたフォルダーの一覧は再利用し、更新操作があったときだけ読み直す。
    const loadingDelay = !hasListing.value ? window.setTimeout(() => showLoading.value = true, 250) : undefined;
    onCleanup(() => {
        controller.abort();
        window.clearTimeout(loadingDelay);
    });
    try {
        const [newRoots, newEntries] = await Promise.all([
            refreshRoots ? fetchRecordingRoots(controller.signal) : undefined,
            root !== null && refreshFolder ? fetchRecordingFolder(root, path, controller.signal) : undefined,
        ]);
        if (controller.signal.aborted) return;
        if (newRoots) roots.value = newRoots;
        if (newEntries) entries.value = newEntries;
        if (root === null ? newRoots === null : newEntries === null) {
            loadError.value = root === null ? '録画フォルダー一覧を取得できませんでした。' : 'フォルダーを読み込めませんでした。';
        } else {
            hasListing.value = true;
        }
    } finally {
        window.clearTimeout(loadingDelay);
        if (!controller.signal.aborted) showLoading.value = false;
    }
}, { immediate: true });

</script>

<style lang="scss" scoped>

.recording-folders {
    flex: 1;
    min-width: 0;

    &__content {
        width: min(100%, 1000px);
        margin-inline: auto;
        padding: 20px;

        @include smartphone-vertical {
            padding: 12px;
        }
    }

    &__header, &__path, &__links {
        display: flex;
        flex-wrap: wrap;
        align-items: baseline;
        gap: 8px 16px;
        margin-bottom: 14px;
        overflow-wrap: anywhere;
    }

    &__header {
        justify-content: space-between;

        h1 {
            font-size: 1.4rem;
        }
    }

    &__links {
        margin-bottom: 0;
    }

    &__player video {
        display: block;
        width: 100%;
        max-height: 70vh;
    }

    &__seek {
        display: grid;
        margin-block: 8px;

        input {
            width: 100%;
            height: 44px;
            accent-color: rgb(var(--v-theme-primary));
        }
    }

    &__qualities {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
        margin-bottom: 8px;

        button {
            min-height: 44px;
            padding: 0 12px;
            border: 1px solid rgb(var(--v-theme-background-lighten-2));
            border-radius: 6px;

            &[aria-pressed='true'] {
                background: rgb(var(--v-theme-background-lighten-2));
                font-weight: bold;
            }
        }
    }

    a, &__text-button {
        color: inherit;
    }

    &__back, &__text-button {
        display: inline-block;
        min-height: 44px;
        padding-block: 10px;
        text-decoration: underline;
    }

    &__list {
        padding: 0;
        margin: 0;
        list-style: none;
        border-top: 1px solid rgb(var(--v-theme-background-lighten-2));
    }

    &__row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        width: 100%;
        min-height: 46px;
        padding: 8px 12px;
        border-bottom: 1px solid rgb(var(--v-theme-background-lighten-2));
        color: inherit;
        text-align: left;
        text-decoration: none;
        overflow-wrap: anywhere;

        &:hover, &:focus-visible {
            background: rgb(var(--v-theme-background-lighten-1));
        }

        small {
            flex: none;
            color: rgb(var(--v-theme-text-darken-1));
            font-size: 0.875rem;
        }
    }
}

</style>
