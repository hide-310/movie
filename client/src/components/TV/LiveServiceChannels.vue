<template>
    <section class="live-service" :aria-label="`${service}のライブチャンネル`">
        <div v-if="selectedChannel !== null" class="live-service__player">
            <div class="live-service__player-header">
                <h2>{{selectedChannel.name}}</h2>
                <a :href="channelURL(selectedChannel)" target="_blank" rel="noopener noreferrer">
                    {{service}}で開く
                </a>
                <v-btn variant="text" @click="selectedChannel = null">閉じる</v-btn>
            </div>
            <iframe v-if="service === 'TVer'" :key="selectedChannel.id"
                :src="channelURL(selectedChannel)" :title="`TVer ${selectedChannel.name}`"
                allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen
                referrerpolicy="strict-origin-when-cross-origin" />
            <template v-if="service === 'ABEMA'">
                <video :key="selectedChannel.id" ref="videoElement" controls autoplay muted playsinline
                    :aria-label="`${selectedChannel.name}のライブ映像`"
                    @resize="playbackHeight = videoElement?.videoHeight || null" />
                <div v-if="playbackError" role="alert">
                    {{playbackError}}
                    <v-btn variant="text" @click="playbackAttempt++">再試行</v-btn>
                </div>
                <p v-else-if="playbackMode === 'checking'" role="status">高画質配信を確認しています…</p>
                <p v-else-if="playbackMode === 'high'">ライブ<span v-if="playbackHeight"> · {{playbackHeight}}p</span></p>
                <p v-else-if="previewLoading" role="status">240pプレビューを読み込んでいます…</p>
                <p v-else>ライブプレビュー<span v-if="playbackHeight"> · {{playbackHeight}}p</span></p>
                <p v-if="previewReason" class="live-service__preview-reason">{{previewReason}}</p>
            </template>
            <p v-else>映像が表示されない場合は、TVerで配信状況をご確認ください。</p>
        </div>

        <p v-if="isLoading" role="status">チャンネル一覧を取得しています…</p>
        <div v-else-if="loadFailed" role="alert">
            チャンネル一覧を取得できませんでした。
            <v-btn variant="text" @click="loadABEMAChannels">再試行</v-btn>
        </div>
        <p v-else-if="channels.length === 0">表示できるチャンネルがありません。</p>
        <div v-else class="live-service__channels">
            <v-btn v-for="channel in channels" :key="channel.id" variant="flat"
                class="live-service__channel" :aria-pressed="selectedChannel?.id === channel.id"
                @click="selectedChannel = channel">
                <span class="live-service__channel-label">
                    <span>{{channel.name}}</span>
                    <span v-if="programTitles.has(channel.id)" class="live-service__program-title"
                        v-html="programTitles.get(channel.id)"></span>
                </span>
            </v-btn>
        </div>
    </section>
</template>

<script setup lang="ts">

import Hls, { type LoaderCallbacks, type LoaderConfiguration, type LoaderContext } from 'hls.js';
import mpegts from 'mpegts.js';
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';

import { inspectABEMAPlaylist } from '@/services/player/ABEMAPlaylist';
import { currentABEMAProgramTitles, loadABEMAProgramGuide } from '@/services/player/ABEMAProgramGuide';
import { IProgramDefault } from '@/services/Programs';
import Utils, { dayjs, ProgramUtils } from '@/utils';

interface LiveServiceChannel {
    id: string;
    name: string;
}

const props = defineProps<{ service: 'ABEMA' | 'TVer' }>();
const emit = defineEmits<{ resize: [] }>();

const channels = ref<LiveServiceChannel[]>(props.service === 'TVer' ? [
    { id: 'ntv', name: '日テレ' },
    { id: 'ex', name: 'テレビ朝日' },
    { id: 'tbs', name: 'TBS' },
    { id: 'tx', name: 'テレ東' },
    { id: 'cx', name: 'フジテレビ' },
] : []);
const selectedChannel = ref<LiveServiceChannel | null>(null);
const isLoading = ref(props.service === 'ABEMA');
const loadFailed = ref(false);
const videoElement = ref<HTMLVideoElement | null>(null);
const playbackMode = ref<'checking' | 'high' | 'preview'>('checking');
const playbackHeight = ref<number | null>(null);
const playbackError = ref('');
const playbackAttempt = ref(0);
const previewLoading = ref(false);
const previewReason = ref('');
const abortController = new AbortController();

const programGuide = shallowRef<Awaited<ReturnType<typeof loadABEMAProgramGuide>>>([]);
const programClock = ref(dayjs().valueOf());
let programClockTimer: number | undefined;
let programGuideTimer: number | undefined;
const programTitles = computed(() => {
    const titles = currentABEMAProgramTitles(programGuide.value, programClock.value);
    return new Map([...titles].map(([id, title]) =>
        [id, ProgramUtils.decorateProgramInfo({ ...IProgramDefault, title }, 'title')] as const));
});

async function refreshABEMAProgramGuide(): Promise<void> {
    try {
        programGuide.value = await loadABEMAProgramGuide(abortController.signal);
        programClock.value = dayjs().valueOf();
    } catch {
        // 番組表の取得に失敗しても、チャンネル一覧と視聴は引き続き利用できる。
    }
}

function channelURL(channel: LiveServiceChannel): string {
    const id = encodeURIComponent(channel.id);
    return props.service === 'TVer' ? `https://tver.jp/live/${id}` : `https://abema.tv/now-on-air/${id}`;
}

async function loadABEMAChannels(): Promise<void> {
    isLoading.value = true;
    loadFailed.value = false;
    try {
        const response = await fetch(`${Utils.api_base_url}/live-services/abema/channels`, {
            signal: abortController.signal,
        });
        if (!response.ok) throw new Error(`ABEMA channel list: HTTP ${response.status}`);
        channels.value = await response.json();
    } catch {
        if (!abortController.signal.aborted) loadFailed.value = true;
    } finally {
        isLoading.value = false;
    }
}

watch([videoElement, playbackAttempt], ([element], _, onCleanup) => {
    if (element === null || selectedChannel.value === null) return;
    playbackError.value = '';
    playbackHeight.value = null;
    previewLoading.value = false;
    previewReason.value = '';
    const channelId = encodeURIComponent(selectedChannel.value.id);
    const video = element;
    const listeners = new AbortController();
    let highQualityPlayer: Hls | null = null;
    let previewPlayer: ReturnType<typeof mpegts.createPlayer> | null = null;
    let playbackTimeout: number | undefined;

    function reportPreviewError(message: string): void {
        window.clearTimeout(playbackTimeout);
        previewLoading.value = false;
        playbackError.value = message;
        const player = previewPlayer;
        previewPlayer = null;
        player?.destroy();
    }

    function monitorPlayback(): void {
        window.clearTimeout(playbackTimeout);
        if (highQualityPlayer !== null) {
            playbackTimeout = window.setTimeout(() => {
                fallbackToPreview('高画質の再生が時間内に始まらなかったため、240pに切り替えました。');
            }, 10_000);
        } else if (previewPlayer !== null) {
            previewLoading.value = true;
            playbackTimeout = window.setTimeout(() => {
                reportPreviewError('240pプレビューの再生を開始できませんでした。');
            }, 12_000);
        }
    }

    function playPreview(): void {
        playbackMode.value = 'preview';
        playbackHeight.value = null;
        if (!mpegts.isSupported()) {
            playbackError.value = 'このブラウザではプレビューを再生できません。ABEMAで開いてください。';
            return;
        }
        const player = mpegts.createPlayer({
            type: 'mpegts',
            isLive: true,
            url: `${Utils.api_base_url}/live-services/abema/channels/${channelId}/mpegts`,
        }, {
            enableStashBuffer: false,
            // HLS から届く映像は数秒単位で増えるため、ライブ端へシークすると再生バッファが枯れる。
            liveBufferLatencyChasing: false,
        });
        previewPlayer = player;
        player.on(mpegts.Events.ERROR, () => {
            reportPreviewError('240pプレビューの再生に失敗しました。');
        });
        player.on(mpegts.Events.LOADING_COMPLETE, () => {
            reportPreviewError('240pプレビューの配信が終了しました。');
        });
        player.attachMediaElement(video);
        monitorPlayback();
        player.load();
        // MSE ソースを付け替えた後にも、ミュート状態で再生を開始する。
        video.muted = true;
        void video.play().catch((error: unknown) => {
            if (previewPlayer !== player) return;
            if (error instanceof DOMException && error.name === 'NotAllowedError') {
                window.clearTimeout(playbackTimeout);
                previewLoading.value = false;
            }
        });
    }

    video.addEventListener('playing', () => {
        window.clearTimeout(playbackTimeout);
        previewLoading.value = false;
    }, { signal: listeners.signal });
    video.addEventListener('waiting', () => {
        if (!video.paused) monitorPlayback();
    }, { signal: listeners.signal });

    onCleanup(() => {
        listeners.abort();
        window.clearTimeout(playbackTimeout);
        highQualityPlayer?.destroy();
        highQualityPlayer = null;
        previewPlayer?.destroy();
        previewPlayer = null;
    });

    if (!Hls.isSupported()) {
        previewReason.value = 'このブラウザでは高画質の再生に対応していません。';
        playPreview();
        return;
    }

    function fallbackToPreview(reason: string): void {
        const player = highQualityPlayer;
        if (player === null) return;
        highQualityPlayer = null;
        player.destroy();
        previewReason.value = reason;
        playPreview();
    }

    const protectedReason = '高画質配信には専用の鍵が必要なため、240pに切り替えました。';
    const unavailableReason = '高画質配信を読み込めなかったため、240pに切り替えました。';

    class ClearPlaylistLoader extends Hls.DefaultConfig.loader {
        override load(context: LoaderContext, config: LoaderConfiguration, callbacks: LoaderCallbacks<LoaderContext>): void {
            if (context.type === 'key') {
                queueMicrotask(() => fallbackToPreview(protectedReason));
                return;
            }
            if (!['manifest', 'level', 'audioTrack', 'subtitleTrack'].includes(context.type)) {
                super.load(context, config, callbacks);
                return;
            }
            super.load(context, config, {
                ...callbacks,
                onSuccess(response, stats, loadedContext, networkDetails) {
                    const playlist = typeof response.data === 'string' ? inspectABEMAPlaylist(response.data) : 'invalid';
                    if (playlist !== 'clear') {
                        queueMicrotask(() => fallbackToPreview(playlist === 'protected' ? protectedReason : unavailableReason));
                        return;
                    }
                    callbacks.onSuccess(response, stats, loadedContext, networkDetails);
                },
            });
        }
    }

    playbackMode.value = 'checking';
    const player = new Hls({ loader: ClearPlaylistLoader, emeEnabled: false });
    highQualityPlayer = player;
    monitorPlayback();
    player.on(Hls.Events.FRAG_BUFFERED, () => {
        playbackMode.value = 'high';
    });
    player.on(Hls.Events.ERROR, (_, data) => {
        if (data.fatal) queueMicrotask(() => fallbackToPreview(unavailableReason));
    });
    player.loadSource(`https://linear-abematv.akamaized.net/channel/${channelId}/playlist.m3u8`);
    player.attachMedia(element);
});

watch([channels, selectedChannel, isLoading, playbackError, playbackMode, previewLoading, programTitles], async () => {
    await nextTick();
    emit('resize');
});
onMounted(() => {
    if (props.service === 'ABEMA') {
        void loadABEMAChannels();
        void refreshABEMAProgramGuide();
        programClockTimer = window.setInterval(() => programClock.value = dayjs().valueOf(), 30 * 1000);
        programGuideTimer = window.setInterval(() => void refreshABEMAProgramGuide(), 15 * 60 * 1000);
    }
    emit('resize');
});
onUnmounted(() => {
    abortController.abort();
    window.clearInterval(programClockTimer);
    window.clearInterval(programGuideTimer);
});

</script>

<style lang="scss" scoped>

.live-service {
    min-width: 0;

    &__player {
        margin-bottom: 16px;
        padding: 12px;
        border-radius: 12px;
        background: rgb(var(--v-theme-background-lighten-1));

        iframe, video {
            display: block;
            width: 100%;
            height: clamp(320px, 66dvh, 760px);
            border: 0;
            border-radius: 8px;
            background: #171414;
        }

        video {
            height: auto;
            aspect-ratio: 16 / 9;
            max-height: 66dvh;
        }

        p {
            margin-top: 8px;
        }
    }

    &__player-header {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 8px 16px;
        margin-bottom: 8px;

        h2 {
            margin-right: auto;
            font-size: 1.125rem;
        }

        a {
            color: rgb(var(--v-theme-text));
        }
    }

    &__channels {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(min(100%, 220px), 1fr));
        gap: 12px;
    }

    &__channel-label {
        display: flex;
        flex-direction: column;
        min-width: 0;
        gap: 4px;
        overflow-wrap: anywhere;
    }

    &__preview-reason, &__program-title {
        color: rgb(var(--v-theme-text-darken-1));
        font-size: 0.875rem;
        line-height: 1.4;
    }

    &__channel {
        min-height: 52px;
        height: auto;
        padding: 12px;
        background: rgb(var(--v-theme-background-lighten-1));
        color: rgb(var(--v-theme-text));
        letter-spacing: normal;
        text-transform: none;
        white-space: normal;

        &[aria-pressed='true'] {
            box-shadow: inset 0 -3px rgb(var(--v-theme-primary));
        }

        :deep(.v-btn__content) {
            min-width: 0;
            white-space: normal;
        }
    }
}

</style>
