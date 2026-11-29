// MapLibre is an ES module only since version 6. Imported by its full URL: an
// import map would need Safari 16.4, MapLibre itself 15.4. index.html preloads
// the same URL and has the stylesheet of the same version.
import * as maplibregl from 'https://unpkg.com/maplibre-gl@6.20.0/dist/maplibre-gl.mjs';

import {
    AREA_NOTES,
    ATTRIBUTION,
    BASEMAP_ATTRIBUTION,
    BASEMAP_STYLE,
    DATA_ATTRIBUTION,
    DEEP_HISTORY_URL,
    DETAIL_MINZOOM,
    FAR_SOURCE_ID,
    FAR_SOURCE_LAYER,
    HOVER_DELAY_MS,
    HOVER_LAYER_ID,
    LAYER_PREFIX,
    LEGEND_URL,
    NETWORK_STYLE,
    OVERVIEW_MINZOOM,
    OVERVIEW_SOURCE_ID,
    OVERVIEW_SOURCE_LAYER,
    PLAY_INTERVAL_MS,
    SOURCE_ID,
    SOURCE_LAYER,
    TILE_ENCODING,
    TIME_MAX_WAIT_MS,
    TIME_SETTLE_MS,
    TIMELINE_URL,
    URL_DEBOUNCE_MS,
    areaBundleURL,
    areasIndexURL,
    areasTilesURL,
    farTilesURL,
    hoverStyle,
    initialMapConfig,
    outlineURL,
    overviewTilesURL,
    spansURL,
    tilesURL,
    unfallkarteURL,
} from './config.js';
import { activityOf, createAreas, readIndex } from './areas.js';
import { SOURCE_LABELS, formatLimit, readLegend } from './legend.js';
import {
    bindLoadingIndicator,
    bindNetworkSwitch,
    buildLegend,
    createTable,
    describeArea,
    fillChangeFrom,
    renderChanges,
    swatch,
} from './panel.js';
import { createAreaSearch } from './search.js';
import { createViewCounter, freeBounds } from './viewport.js';
import { createTimeline, formatDate, formatKm, formatShortDate } from './timeline.js';
import {
    MOBILE_QUERY,
    bindZoomLinks,
    foldAttributionOnPhone,
    isPanelCollapsed,
    setPanelCollapsed,
    setupPanel,
    setupTooltips,
    trackCornerHeight,
    trackTimelineHeight,
} from './ui.js';

const HIT_PADDING = 6;
const OPEN_END = 99991231;

// Versions valid at the selected snapshot: f <= t_selected < t. The selected
// snapshot key lives in the style's global state, so moving the slider changes
// one value instead of filters on every layer.
const AT_SELECTED_TIME = ['all',
    ['<=', ['to-number', ['get', 'f']], ['to-number', ['global-state', 't']]],
    ['>', ['to-number', ['get', 't']], ['to-number', ['global-state', 't']]],
];

// A direction with a limit of its own is drawn to its side of the road, the
// side its traffic drives on; the whole way is centred.
function sideOffset(stops) {
    const expr = ['interpolate', ['linear'], ['zoom']];
    for (const [zoom, offset] of stops) {
        expr.push(zoom, ['match', ['get', 'side'], 'l', -offset, 'r', offset, 0]);
    }
    return expr;
}

function hitBox(point) {
    return [
        [point.x - HIT_PADDING, point.y - HIT_PADDING],
        [point.x + HIT_PADDING, point.y + HIT_PADDING],
    ];
}

function keyToIso(key) {
    const s = String(key);
    return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
}

// `fresh`: ask the server every time (a cheap 304 if unchanged). For the timeline,
// which names the current build; the build's own files never change.
async function fetchJSON(url, { fresh = false } = {}) {
    const response = await fetch(url, fresh ? { cache: 'no-cache' } : undefined);
    if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
    return response.json();
}

// Optional data: without it the page still works, the feature is just missing.
function optionalJSON(url, what, options) {
    return fetchJSON(url, options).catch((error) => {
        console.warn(`${what} unavailable:`, error);
        return null;
    });
}

// The basemap style, with its own credit in place of the one in its TileJSON
// (explicit source options win over TileJSON in MapLibre). If it cannot be read
// here, MapLibre loads it from the URL, with the longer credit.
async function basemapStyle(url) {
    try {
        const style = await fetchJSON(url);
        for (const source of Object.values(style.sources ?? {})) {
            if (source.type === 'vector') source.attribution = BASEMAP_ATTRIBUTION;
        }
        return style;
    } catch (error) {
        console.warn('basemap style:', error);
        return url;
    }
}

function debounce(fn, ms) {
    let timer = null;
    return (...args) => {
        if (timer !== null) window.clearTimeout(timer);
        timer = window.setTimeout(() => {
            timer = null;
            fn(...args);
        }, ms);
    };
}

// Applying a date makes MapLibre re-filter every loaded tile of the history
// source in its workers. Dragging the timeline would queue one of those per step,
// each finishing after the pointer has long moved on. So only the newest date is
// applied: after the input rests for TIME_SETTLE_MS, at least every
// TIME_MAX_WAIT_MS while it keeps moving, and never while the previous date is
// still being drawn.
function createTimeApplier(map) {
    let wanted = null;
    let applied = null;
    let busy = false;
    let timer = null;
    let burstStart = 0;
    const waiters = [];

    const isSettled = () => !busy && timer === null && wanted === applied;
    const notify = () => {
        if (isSettled()) waiters.splice(0).forEach((resolve) => resolve());
    };

    function schedule(delay) {
        if (timer !== null) window.clearTimeout(timer);
        timer = window.setTimeout(flush, delay);
    }

    function flush() {
        timer = null;
        // Retried once the date being drawn is done.
        if (busy) return;
        if (wanted === applied) {
            notify();
            return;
        }
        applied = wanted;
        busy = true;
        burstStart = 0;
        map.setGlobalStateProperty('t', applied);
        let done = false;
        const finish = () => {
            if (done) return;
            done = true;
            busy = false;
            if (wanted !== applied) schedule(0);
            else notify();
        };
        map.once('idle', finish);
        // Never stay blocked if idle does not come, e.g. while the map is panned.
        window.setTimeout(finish, 3000);
    }

    return {
        request(key, { immediate = false } = {}) {
            wanted = key;
            const now = performance.now();
            if (!burstStart) burstStart = now;
            const delay = immediate ? 0
                : Math.min(TIME_SETTLE_MS, Math.max(0, TIME_MAX_WAIT_MS - (now - burstStart)));
            schedule(delay);
        },
        settled() {
            return new Promise((resolve) => {
                if (isSettled()) resolve();
                else waiters.push(resolve);
            });
        },
    };
}

// Each network is drawn three times: far out below OVERVIEW_MINZOOM, from the
// merged overview layer up to DETAIL_MINZOOM, from the detail layer above it; each
// time as a line in the colour of its limit, and dashes in the colour of the
// conditional limit on top where there is one.
const TIERS = {
    far: { source: FAR_SOURCE_ID, sourceLayer: FAR_SOURCE_LAYER, zooms: { maxzoom: OVERVIEW_MINZOOM } },
    lo: { source: OVERVIEW_SOURCE_ID, sourceLayer: OVERVIEW_SOURCE_LAYER,
        zooms: { minzoom: OVERVIEW_MINZOOM, maxzoom: DETAIL_MINZOOM } },
    detail: { source: SOURCE_ID, sourceLayer: SOURCE_LAYER, zooms: { minzoom: DETAIL_MINZOOM } },
};
const lineLayerId = (tier, net, cond = false) => `${LAYER_PREFIX}${tier}-${net}${cond ? '-cond' : ''}`;
const hoverLayerId = (net) => `${HOVER_LAYER_ID}-${net}`;

function lineFilter(categories, cond) {
    const parts = ['all', ['in', ['get', 'category'], ['literal', categories]], AT_SELECTED_TIME];
    if (cond) parts.push(['!=', ['coalesce', ['get', 'cc'], ''], '']);
    return parts;
}

function lineLayerSpec(legend, tier, net, categories, cond) {
    const t = TIERS[tier];
    const style = NETWORK_STYLE[net] ?? NETWORK_STYLE.n;
    return {
        id: lineLayerId(tier, net, cond),
        type: 'line',
        source: t.source,
        'source-layer': t.sourceLayer,
        ...t.zooms,
        filter: lineFilter(categories, cond),
        layout: {
            'line-cap': 'butt',
            'line-join': 'round',
            ...(cond ? {} : { 'line-sort-key': legend.sortKey() }),
        },
        paint: {
            'line-color': cond ? legend.conditionalColor() : legend.categoryColor(),
            'line-width': style.width,
            'line-offset': sideOffset(style.offset),
            ...(cond ? { 'line-dasharray': legend.conditional.dash ?? [1.2, 1.2] } : {}),
        },
    };
}

function osmWayId(id) {
    const match = /^way\/(\d+)/.exec(String(id ?? ''));
    return match ? match[1] : null;
}

const DIRECTION_LABELS = {
    r: 'gilt für die Fahrtrichtung auf dieser Straßenseite (maxspeed:forward)',
    l: 'gilt für die Fahrtrichtung auf dieser Straßenseite (maxspeed:backward)',
};

// The popup file has one record of six bytes per version id (vid, the tiles'
// feature id): cf and ct as snapshot indices (uint16, 0xFFFF: still so), pc and nc
// as indices into the timeline's `categories` (uint8, 0xFF: none). One range
// request per clicked line; a server that ignores ranges sends the whole file.
const SPAN_SIZE = 6;
function createSpanReader(url, timeline) {
    const keys = timeline.snapshots.map((s) => s.key);
    const categories = timeline.categories ?? [];
    const cache = new Map();
    return async (vid) => {
        if (!Number.isInteger(vid) || vid <= 0) throw new Error(`no version id: ${vid}`);
        if (cache.has(vid)) return cache.get(vid);
        const start = vid * SPAN_SIZE;
        const response = await fetch(url, { headers: { Range: `bytes=${start}-${start + SPAN_SIZE - 1}` } });
        if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
        let buffer = await response.arrayBuffer();
        if (response.status === 200) buffer = buffer.slice(start, start + SPAN_SIZE);
        if (buffer.byteLength < SPAN_SIZE) throw new Error(`${url}: no record for ${vid}`);
        const view = new DataView(buffer);
        const cti = view.getUint16(2, true);
        const pci = view.getUint8(4);
        const nci = view.getUint8(5);
        const span = {
            cf: keys[view.getUint16(0, true)],
            ct: cti === 0xffff ? OPEN_END : keys[cti],
            pc: pci === 0xff ? null : categories[pci],
            nc: nci === 0xff ? null : categories[nci],
        };
        if (span.cf === undefined || span.ct === undefined) throw new Error(`${url}: bad record for ${vid}`);
        cache.set(vid, span);
        return span;
    };
}

// Built with DOM nodes and textContent: names and tags come from OSM data.
//
// The dates are those of the category, not of the version under the pointer: a
// moved node or a new name makes a new version, but the limit stays what it was,
// so the popup says since when the line has had this limit (cf) and until when
// (ct), and what came before (pc) and after (nc). They are not in the tiles but in
// the popup file: `span` is undefined while it loads, null if it could not be read.
function popupContent(props, { legend, snapshots, span, links }) {
    const keys = snapshots.map((s) => s.key);
    const between = (i) => `zwischen ${formatShortDate(snapshots[i - 1].date)} und ${formatShortDate(snapshots[i].date)}`;

    const node = (tag, cls, text) => {
        const n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text !== undefined) n.textContent = text;
        return n;
    };
    const net = legend.netOf(props.category);
    const cls = legend.classOf(props.category);
    const card = node('div', 'pop-card');
    card.append(node('div', 'pop-eyebrow',
        `Tempolimit · ${net ? legend.netSingular(net) : 'Straße'}${props.hw ? ` · ${props.hw}` : ''}`));
    card.append(node('div', 'pop-title', props.name || 'ohne Namen'));

    const hero = node('div', 'pop-cat');
    hero.append(props.cc ? swatch(legend.colorOf(cls), legend.conditional.dash, legend.colorOf(props.cc))
        : swatch(legend.colorOf(cls)));
    hero.append(node('span', null, formatLimit(props.ms ?? '', props.src ?? '')));
    card.append(hero);

    // Another class on the same network is named by its class; on another network,
    // with the network, since that is what changed.
    const labelOf = (category) => {
        const c = legend.classOf(category);
        if (!c) return category;
        const n = legend.netOf(category);
        return n === net ? legend.classLabel(c) : `${legend.classLabel(c)} (${legend.netLabel(n)})`;
    };
    const table = node('table', 'pop-table');
    const row = (label, value, meta) => {
        const tr = node('tr');
        const td = node('td');
        td.append(document.createTextNode(value));
        if (meta) td.append(node('span', 'pop-meta', meta));
        tr.append(node('td', null, label), td);
        table.append(tr);
    };
    if (props.src && props.src !== 'unparsed') row('Angabe', SOURCE_LABELS[props.src] ?? props.src);
    else if (props.ms && props.src !== 'unparsed') row('Angabe', 'nur der Wert');
    if (props.cond) {
        row('Bedingt', props.cond, props.cc ? `gestrichelt: ${legend.classLabel(props.cc)}` : null);
    }
    if (DIRECTION_LABELS[props.side]) row('Richtung', DIRECTION_LABELS[props.side]);
    if (span === undefined) {
        row('Seit', '…');
        row('Bis', '…');
    } else if (span === null) {
        row('Seit', '–', 'Verlauf gerade nicht abrufbar');
    } else {
        const from = keys.indexOf(span.cf);
        const until = span.ct === OPEN_END ? -1 : keys.indexOf(span.ct);
        if (from <= 0) {
            row('Seit', `spätestens ${formatDate(snapshots[0].date)}`, 'schon im ersten Stand dieser Karte');
        } else {
            row('Seit', formatDate(keyToIso(span.cf)), `eingetragen ${between(from)}`);
            row('Vorher', span.pc ? labelOf(span.pc) : 'nicht unter dieser ID erfasst');
        }
        if (span.ct === OPEN_END) {
            row('Bis', `heute (Stand ${formatShortDate(snapshots[snapshots.length - 1].date)})`);
        } else {
            row('Bis', formatDate(keyToIso(span.ct)), until > 0 ? `geändert ${between(until)}` : null);
            row('Danach', span.nc ? labelOf(span.nc) : 'nicht mehr unter dieser ID erfasst');
        }
    }
    card.append(table);

    const foot = node('div', 'pop-foot');
    const link = (href, label) => {
        const a = node('a', null, label);
        a.href = href;
        a.target = '_blank';
        a.rel = 'noopener';
        foot.append(a);
    };
    const wayId = osmWayId(props.id);
    if (wayId) {
        link(`https://www.openstreetmap.org/way/${wayId}`, `OSM-Way ${wayId}`);
        link(DEEP_HISTORY_URL(wayId), 'Versionsgeschichte');
    }
    if (links?.unfallkarte) link(links.unfallkarte, 'Unfallkarte hier');
    if (foot.childElementCount) card.append(foot);
    return card;
}

function initialIndex(snapshots) {
    const wanted = new URLSearchParams(window.location.search).get('t');
    if (!wanted) return snapshots.length - 1;
    // The latest snapshot at or before the requested date.
    let index = 0;
    snapshots.forEach((s, i) => {
        if (s.date <= wanted) index = i;
    });
    return index;
}

// ?t= for the date (left out for the newest), ?area= for the area (left out for
// the region as a whole), ?net= for a network, ?view=1 while the numbers count
// what the map shows, so a view can be shared.
function writeStateToURL(snapshots, index, areaSlug, topSlug, network, inView) {
    const url = new URL(window.location.href);
    if (index === snapshots.length - 1) url.searchParams.delete('t');
    else url.searchParams.set('t', snapshots[index].date);
    if (!areaSlug || areaSlug === topSlug) url.searchParams.delete('area');
    else url.searchParams.set('area', areaSlug);
    if (network === 'all') url.searchParams.delete('net');
    else url.searchParams.set('net', network);
    if (inView) url.searchParams.set('view', '1');
    else url.searchParams.delete('view');
    window.history.replaceState(window.history.state, '', url);
}

// Numbers for the whole extract, from the timeline, when no area data is there.
function extractScope(timeline) {
    return {
        name: timeline.region || 'Region',
        area: null,
        kmByGroup: new Map(timeline.groups.map((g) => [g.id, g.km])),
        condByNet: new Map((timeline.conditional ?? []).map((c) => [c.net, c.km])),
        notes: AREA_NOTES[timeline.region?.toLowerCase()] ?? [],
    };
}

// The periods checked by hand (AREA_NOTES) of an area and the areas it lies in.
function notesFor(area, areas) {
    const notes = [];
    for (let a = area; a; a = a.parent ? areas?.get(a.parent) : null) notes.push(...(AREA_NOTES[a.slug] ?? []));
    return notes;
}

function areaScope(area, legend, snapshots, areas) {
    const zeros = snapshots.map(() => 0);
    return {
        name: area.name,
        area,
        kmByGroup: new Map(legend.groups.map((g) => [g.id, area.km[g.id] ?? zeros])),
        condByNet: new Map(legend.networks.map((n) => [n.id, area.cond?.[n.id] ?? zeros])),
        notes: notesFor(area, areas),
    };
}

async function main() {
    // Since MapLibre 6 its workers load a module of their own: started now, they
    // arrive while the data below loads instead of after it.
    maplibregl.prewarm();
    setupTooltips();
    setupPanel();
    trackTimelineHeight();

    // The sources name their credit themselves (DATA_ATTRIBUTION), so the protocol
    // needs no archive metadata.
    const protocol = new pmtiles.Protocol();
    maplibregl.addProtocol('pmtiles', protocol.tile);

    const timelineLoaded = fetchJSON(TIMELINE_URL, { fresh: true });
    // The areas' index and the region's outline come with the timeline; an area's
    // numbers only when it is picked, with its bundle.
    const areasLoaded = timelineLoaded.then(({ build }) => Promise.all([
        optionalJSON(areasIndexURL(build), 'area index'),
        optionalJSON(outlineURL(build), 'region outline'),
    ]));
    const [timeline, legendData, basemap, [areasIndex, outline]] = await Promise.all([
        timelineLoaded,
        fetchJSON(LEGEND_URL),
        basemapStyle(BASEMAP_STYLE),
        areasLoaded,
    ]);
    const { snapshots, build } = timeline;
    const n = snapshots.length;
    const zeros = snapshots.map(() => 0);
    const legend = readLegend(legendData, timeline.groups.map((g) => g.id));
    const { groups } = legend;
    const areaIndex = areasIndex ? readIndex(areasIndex) : null;
    const bundles = new Map();
    const loadBundle = (bundle) => {
        if (!bundles.has(bundle)) {
            const loading = fetchJSON(areaBundleURL(build, bundle));
            loading.catch(() => bundles.delete(bundle));
            bundles.set(bundle, loading);
        }
        return bundles.get(bundle);
    };
    const readSpan = createSpanReader(spansURL(build), timeline);

    // The legend lists the classes the region has at some date, and always
    // "keine Angabe"; the others (no limit, in a city) would only be zeros.
    const regionKm = new Map(timeline.groups.map((g) => [g.id, g.km]));
    const rows = legend.classes
        .filter((c) => c.id === 'unk' || legend.groupsOfClass(c.id).some((g) => regionKm.get(g.id)?.some((v) => v > 0)))
        .map((c) => ({ id: c.id, label: c.label, color: c.color }));

    if (timeline.region) document.getElementById('region-name').textContent = timeline.region;
    document.getElementById('range-start').textContent = formatDate(snapshots[0].date);
    document.getElementById('range-end').textContent = formatDate(snapshots[n - 1].date);

    const map = new maplibregl.Map({
        container: 'map',
        style: basemap,
        center: initialMapConfig.center,
        zoom: initialMapConfig.zoom,
        minZoom: initialMapConfig.minZoom,
        maxZoom: initialMapConfig.maxZoom,
        hash: true,
        attributionControl: false,
    });
    window.historyMap = map;
    bindLoadingIndicator(map);
    bindZoomLinks(map);
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 120 }), 'bottom-left');
    // Bottom right, under the timeline: the attribution starts open and folds to
    // its ⓘ once the map is dragged.
    map.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: ATTRIBUTION }),
        'bottom-right');
    trackCornerHeight(map);
    foldAttributionOnPhone(map);

    let index = initialIndex(snapshots);
    const askedNet = new URLSearchParams(window.location.search).get('net');
    let network = legend.networks.some((nw) => nw.id === askedNet) ? askedNet : 'all';
    const hiddenClasses = new Set();
    let condShown = true;

    map.on('load', () => {
        // Set before the layers exist, so their first render is already filtered.
        map.setGlobalStateProperty('t', snapshots[index].key);
        const tiles = { type: 'vector', encoding: TILE_ENCODING, attribution: DATA_ATTRIBUTION };
        map.addSource(SOURCE_ID, { ...tiles, url: tilesURL(build) });
        map.addSource(OVERVIEW_SOURCE_ID, { ...tiles, url: overviewTilesURL(build) });
        map.addSource(FAR_SOURCE_ID, { ...tiles, url: farTilesURL(build) });

        const nets = legend.networks.map((nw) => nw.id);
        // Side streets first, so main roads are drawn over them.
        const drawOrder = [...nets].reverse();
        const netShown = (net) => network === 'all' || network === net;
        const isShown = (g) => netShown(g.net) && !hiddenClasses.has(g.cls);
        const shownOfNet = (net) => legend.groupsOfNet(net).filter(isShown).map((g) => g.id);

        // The halo is switched with feature-state rather than a filter, so a hover
        // never touches the layer's filter. Invisible except on the hovered version.
        for (const net of drawOrder) {
            const style = NETWORK_STYLE[net] ?? NETWORK_STYLE.n;
            map.addLayer({
                id: hoverLayerId(net),
                type: 'line',
                source: SOURCE_ID,
                'source-layer': SOURCE_LAYER,
                minzoom: DETAIL_MINZOOM,
                filter: lineFilter(legend.groupsOfNet(net).map((g) => g.id), false),
                layout: { 'line-cap': 'round' },
                paint: {
                    'line-color': hoverStyle.color,
                    'line-width': hoverStyle.width,
                    'line-opacity': ['case', ['boolean', ['feature-state', 'hover'], false], hoverStyle.opacity, 0],
                    'line-blur': 2,
                    'line-offset': sideOffset(style.offset),
                },
            });
        }
        for (const tier of Object.keys(TIERS)) {
            for (const net of drawOrder) {
                const categories = legend.groupsOfNet(net).map((g) => g.id);
                map.addLayer(lineLayerSpec(legend, tier, net, categories, false));
                map.addLayer(lineLayerSpec(legend, tier, net, categories, true));
            }
        }
        // Only the detail layers carry ids and tags, so only they are hit-tested.
        const historyIds = nets.map((net) => lineLayerId('detail', net));

        // A hidden class, or a network not shown, is gone from the map and from the
        // numbers under it.
        const applyShown = () => {
            for (const net of nets) {
                const shown = shownOfNet(net);
                for (const tier of Object.keys(TIERS)) {
                    for (const cond of [false, true]) {
                        const id = lineLayerId(tier, net, cond);
                        if (!map.getLayer(id)) continue;
                        const visible = shown.length > 0 && (!cond || condShown);
                        if (visible) map.setFilter(id, lineFilter(shown, cond));
                        map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none');
                    }
                }
            }
        };

        const legendHolder = document.getElementById('legend-items');
        const legendRows = buildLegend(legendHolder, rows, snapshots, (cls, visible) => {
            if (visible) hiddenClasses.delete(cls);
            else hiddenClasses.add(cls);
            applyShown();
            recount();
        });
        const condRow = buildLegend(document.getElementById('legend-conditional'), [{
            id: 'cond', label: legend.conditional.label, color: '#d1d5db', dash: legend.conditional.dash, over: '#4b5563',
        }], snapshots, (_, visible) => {
            condShown = visible;
            applyShown();
        });
        const table = createTable(snapshots);

        const readoutDate = document.getElementById('tl-date');
        const readoutTotal = document.getElementById('tl-total');
        const scopeArea = document.getElementById('tl-scope');
        const scopeView = document.getElementById('tl-scope-view');
        const readoutWhat = document.getElementById('tl-what');
        const legendDate = document.getElementById('legend-date');
        const changeTo = document.getElementById('change-to');
        const playButton = document.getElementById('tl-play');
        const applier = createTimeApplier(map);
        // The numbers under the map are those of `scope`: the area picked
        // (`areaNumbers`), or, while `wantView` and the map is close enough, those
        // of what it shows (`inView`).
        let scope = extractScope(timeline);
        let areaNumbers = scope;
        let wantView = new URLSearchParams(window.location.search).has('view');
        let inView = false;
        const writeURL = debounce(() => writeStateToURL(snapshots, index, areaNumbers.area?.slug,
            areaIndex?.list[0]?.slug, network, wantView), URL_DEBOUNCE_MS);
        let playing = false;
        let playTimer = null;
        let changeFrom = () => 0;

        const condRows = new Map(nets.map((net, i) => [net, groups.length + i]));
        const viewCounter = createViewCounter(map, {
            snapshots,
            rows: groups.length + nets.length,
            rowOf: new Map(groups.map((g, i) => [g.id, i])),
            extraRowOf: (props) => (props.cc ? condRows.get(legend.netOf(props.category)) : undefined),
            tiers: [
                { source: OVERVIEW_SOURCE_ID, sourceLayer: OVERVIEW_SOURCE_LAYER, minzoom: OVERVIEW_MINZOOM, maxzoom: DETAIL_MINZOOM },
                { source: SOURCE_ID, sourceLayer: SOURCE_LAYER, minzoom: DETAIL_MINZOOM, maxzoom: Infinity },
            ],
        });

        // km of a class on the networks shown, whether the class is hidden or not;
        // and of the conditional limits.
        const kmOfClass = (cls) => {
            const series = zeros.slice();
            for (const g of legend.groupsOfClass(cls)) {
                if (!netShown(g.net)) continue;
                const km = scope.kmByGroup.get(g.id) ?? zeros;
                for (let i = 0; i < n; i += 1) series[i] += km[i];
            }
            return series;
        };
        const condKm = () => {
            const series = zeros.slice();
            for (const net of nets) {
                if (!netShown(net)) continue;
                const km = scope.condByNet.get(net) ?? zeros;
                for (let i = 0; i < n; i += 1) series[i] += km[i];
            }
            return series;
        };

        // What the line, the bars, the total and the tables count: the area's km of
        // the categories shown, and what changed in OSM among them.
        const counted = () => {
            const shown = groups.filter(isShown);
            const all = shown.length === groups.length;
            const steps = activityOf(scope.area, n, {
                groups: areaIndex?.groups, shown: all ? null : new Set(shown.map((g) => g.id)), classOf: legend.classOf,
            });
            return {
                total: snapshots.map((_, i) => shown.reduce((sum, g) => sum + (scope.kmByGroup.get(g.id)?.[i] ?? 0), 0)),
                steps,
            };
        };
        let counts = counted();

        const updateChanges = () => {
            changeTo.textContent = formatShortDate(snapshots[index].date);
            renderChanges(rows, kmOfClass, snapshots, changeFrom(), index, hiddenClasses);
        };

        // The switch names the area and marks what the numbers count. A note under
        // the total says when classes or a network are left out (on hover, which are
        // counted), and when the map is too far out to count what it shows.
        const describeReadout = () => {
            scopeArea.textContent = areaNumbers.name;
            scopeArea.setAttribute('aria-checked', String(!inView));
            scopeView.setAttribute('aria-checked', String(inView));
            scopeView.classList.toggle('is-off', !viewCounter.canCount());
            const shownRows = rows.filter((r) => !hiddenClasses.has(r.id));
            const notes = [];
            if (network !== 'all') notes.push(`nur ${legend.netLabel(network)}`);
            if (hiddenClasses.size) {
                notes.push(shownRows.length === 0 ? 'kein Tempolimit gewählt'
                    : `${shownRows.length} von ${rows.length} Tempolimits`);
            }
            if (wantView && !inView) notes.push(`Ausschnitt ab Zoomstufe ${OVERVIEW_MINZOOM}`);
            readoutWhat.textContent = notes.join(' · ');
            readoutWhat.hidden = !notes.length;
            if (!hiddenClasses.size) delete readoutWhat.dataset.tip;
            else {
                readoutWhat.dataset.tip = shownRows.length ? `Gezählt: ${shownRows.map((r) => r.label).join(', ')}.`
                    : 'Alle Tempolimits sind ausgeblendet.';
            }
        };

        // Readout, legend, chart and table follow at once; the map gets the date
        // through the applier.
        const show = (i) => {
            index = i;
            readoutDate.textContent = formatDate(snapshots[i].date);
            readoutTotal.textContent = formatKm(counts.total[i]);
            legendDate.textContent = formatShortDate(snapshots[i].date);
            legendRows.update(i);
            condRow.update(i);
            updateChanges();
            applier.request(snapshots[i].key, { immediate: playing });
            writeURL();
        };

        const control = createTimeline(document.getElementById('timeline'), {
            snapshots,
            values: counts.total,
            label: 'Datenstand wählen',
            onChange: show,
            notes: scope.notes,
        });

        // Everything under the map that follows the area, the networks and the
        // classes shown.
        function recount() {
            counts = counted();
            legendRows.setData(new Map(rows.map((r) => [r.id, kmOfClass(r.id)])));
            condRow.setData(new Map([['cond', condKm()]]));
            control.setValues(counts.total, { steps: counts.steps, notes: scope.notes });
            table.setValues(counts.total, counts.steps,
                hiddenClasses.size || network !== 'all' ? 'Auswahl' : 'gesamt');
            describeReadout();
            readoutTotal.textContent = formatKm(counts.total[index]);
            updateChanges();
            writeURL();
        }

        const setScope = (next) => {
            scope = next;
            recount();
        };

        bindNetworkSwitch(legend.networks, network, (next) => {
            network = next;
            applyShown();
            recount();
        });
        applyShown();

        // What the map shows (viewport.js): counted once it has drawn a move, and
        // the area's numbers again where it is too far out for a count.
        // The readout first, so the note it may drop no longer takes room from the
        // map when the free part is measured.
        let countedBounds = null;
        const updateView = () => {
            inView = wantView && viewCounter.canCount();
            describeReadout();
            countedBounds = inView ? freeBounds(map) : null;
            const km = countedBounds && viewCounter.count(countedBounds);
            inView = Boolean(km);
            setScope(km ? {
                name: 'Ausschnitt',
                area: null,
                kmByGroup: new Map(groups.map((g, i) => [g.id, km[i]])),
                condByNet: new Map(nets.map((net, i) => [net, km[groups.length + i]])),
                notes: [],
            } : areaNumbers);
        };
        // A new area's numbers. Picked by hand, it ends the count of the view.
        const setArea = (next, { keepView = false } = {}) => {
            areaNumbers = next;
            if (!keepView) wantView = false;
            updateView();
        };
        let viewStale = wantView;
        let viewTimer = null;
        const staleView = () => {
            if (wantView) viewStale = true;
        };
        map.on('moveend', () => {
            staleView();
            describeReadout();
        });
        map.on('resize', staleView);
        map.on('idle', () => {
            if (!viewStale) return;
            viewStale = false;
            window.clearTimeout(viewTimer);
            viewTimer = window.setTimeout(updateView, 150);
        });
        // The panel folding, or the timeline growing a line, changes what they cover.
        const covers = new ResizeObserver(() => {
            if (!inView || String(freeBounds(map)) === String(countedBounds)) return;
            viewStale = true;
            map.triggerRepaint();
        });
        covers.observe(document.getElementById('panel'));
        covers.observe(document.getElementById('timeline-panel'));
        scopeArea.addEventListener('click', () => {
            if (!wantView) return;
            wantView = false;
            updateView();
        });
        scopeView.addEventListener('click', () => {
            wantView = true;
            if (viewCounter.canCount()) updateView();
            else {
                describeReadout();
                writeURL();
                viewStale = true;
                map.easeTo({ zoom: OVERVIEW_MINZOOM + 0.5 });
            }
        });

        changeFrom = fillChangeFrom(snapshots, updateChanges);

        // On a phone the unfolded panel covers the map, so it folds while an
        // area is picked and comes back as it was afterwards.
        let reopenPanel = false;
        // The first area is the one the page starts with, not one picked.
        let firstArea = true;
        const areas = areaIndex ? createAreas(map, {
            index: areaIndex,
            loadBundle,
            tilesURL: areasTilesURL(build),
            encoding: TILE_ENCODING,
            outline,
            onSelect: (area) => {
                setSearchValue(area);
                describeArea(area, areas);
                setArea(areaScope(area, legend, snapshots, areas), { keepView: firstArea });
                firstArea = false;
            },
            onPicking: (on) => {
                document.body.classList.toggle('is-picking', on);
                if (on) {
                    reopenPanel = window.matchMedia(MOBILE_QUERY).matches && !isPanelCollapsed();
                    if (reopenPanel) setPanelCollapsed(true);
                } else if (reopenPanel) {
                    reopenPanel = false;
                    setPanelCollapsed(false);
                }
            },
        }) : null;
        const setSearchValue = areas ? createAreaSearch(
            document.getElementById('area-search'), document.getElementById('area-results'), areas,
            { onPick: (slug) => areas.select(slug, { fit: slug !== areas.top.slug }) },
        ) : () => {};
        const pickButton = document.getElementById('area-pick');
        if (areas) {
            pickButton.addEventListener('click', () => areas.setPicking(!areas.picking));
            areas.select(new URLSearchParams(window.location.search).get('area') ?? areas.top.slug,
                { fit: Boolean(new URLSearchParams(window.location.search).get('area')) });
        } else {
            document.querySelector('.legend-section[data-section="area"]').hidden = true;
            setArea(scope, { keepView: true });
        }

        const stop = () => {
            playing = false;
            if (playTimer !== null) window.clearTimeout(playTimer);
            playTimer = null;
            playButton.classList.remove('is-playing');
            playButton.setAttribute('aria-label', 'Abspielen');
            playButton.title = 'Abspielen';
        };
        // One step, then wait until the map has drawn it before scheduling the
        // next, so a slow device plays slower instead of piling up work.
        const step = async () => {
            if (!playing) return;
            if (control.get() >= n - 1) {
                stop();
                return;
            }
            const started = performance.now();
            control.set(control.get() + 1);
            await applier.settled();
            if (!playing) return;
            playTimer = window.setTimeout(step, Math.max(0, PLAY_INTERVAL_MS - (performance.now() - started)));
        };
        playButton.addEventListener('click', () => {
            if (playing) {
                stop();
                return;
            }
            playing = true;
            playButton.classList.add('is-playing');
            playButton.setAttribute('aria-label', 'Anhalten');
            playButton.title = 'Anhalten';
            if (control.get() === n - 1) {
                control.set(0);
                applier.settled().then(() => {
                    if (playing) playTimer = window.setTimeout(step, PLAY_INTERVAL_MS);
                });
            } else {
                step();
            }
        });
        document.getElementById('tl-prev').addEventListener('click', () => {
            stop();
            control.set(control.get() - 1);
        });
        document.getElementById('tl-next').addEventListener('click', () => {
            stop();
            control.set(control.get() + 1);
        });
        document.getElementById('timeline').addEventListener('pointerdown', stop);

        control.set(index, { notify: false });
        show(index);

        // Hover and click query the drawn detail layers, so a hidden class or a
        // version not valid at the selected date can never be hit. While an area is
        // being picked on the map, lines are left alone.
        // Closed by the click handler below, not by MapLibre: with closeOnClick, a
        // click on a second line while one popup is open opened it and closed it again.
        const popup = new maplibregl.Popup({ closeButton: true, closeOnClick: false, maxWidth: '320px' });
        const query = (point) => {
            const layers = historyIds.filter((id) => map.getLayer(id)
                && map.getLayoutProperty(id, 'visibility') !== 'none');
            return layers.length ? map.queryRenderedFeatures(hitBox(point), { layers }) : [];
        };

        let target = null;
        let shown = null;
        let frame = null;
        let popupToken = null;
        let hoverTimer = null;
        let pointer = null;
        const setHalo = (vid) => {
            const ref = (id) => ({ source: SOURCE_ID, sourceLayer: SOURCE_LAYER, id });
            if (shown !== null) map.removeFeatureState(ref(shown), 'hover');
            shown = vid;
            if (vid !== null) map.setFeatureState(ref(vid), { hover: true });
        };
        const applyHover = () => {
            hoverTimer = null;
            if (target !== shown) setHalo(target);
        };
        map.on('mousemove', (event) => {
            pointer = event.point;
            if (frame !== null) return;
            frame = requestAnimationFrame(() => {
                frame = null;
                const picking = areas?.picking;
                const top = picking ? null : query(pointer)[0] ?? null;
                const canvas = map.getCanvas();
                const cursor = picking ? '' : top ? 'pointer' : '';
                if (canvas.style.cursor !== cursor) canvas.style.cursor = cursor;
                const next = top?.id ?? null;
                if (next === target) return;
                target = next;
                if (hoverTimer !== null) window.clearTimeout(hoverTimer);
                hoverTimer = window.setTimeout(applyHover, HOVER_DELAY_MS);
            });
        });
        map.on('mouseout', () => {
            if (hoverTimer !== null) window.clearTimeout(hoverTimer);
            hoverTimer = null;
            target = null;
            map.getCanvas().style.cursor = '';
            setHalo(null);
        });

        map.on('click', (event) => {
            if (areas?.picking) return;
            const top = query(event.point)[0] ?? null;
            if (!top) {
                popup.remove();
                return;
            }
            // The popup opens at once with what the tile knows; the dates of the
            // limit come from the popup file and fill in when they arrive.
            const props = { ...top.properties };
            const links = {
                unfallkarte: unfallkarteURL({ zoom: Math.max(map.getZoom(), 16), lat: event.lngLat.lat, lng: event.lngLat.lng }),
            };
            const context = { legend, snapshots, links };
            const token = Symbol('popup');
            popupToken = token;
            popup
                .setLngLat(event.lngLat)
                .setDOMContent(popupContent(props, { ...context, span: undefined }))
                .addTo(map);
            readSpan(top.id).then(
                (span) => ({ span }),
                (error) => {
                    console.warn('popup dates unavailable:', error);
                    return { span: null };
                },
            ).then(({ span }) => {
                if (popupToken === token && popup.isOpen()) popup.setDOMContent(popupContent(props, { ...context, span }));
            });
        });
    });

    map.on('error', (event) => {
        console.error('map error', event?.error ?? event);
    });
}

main().catch((error) => {
    console.error(error);
    const node = document.getElementById('fatal');
    node.textContent = `Karte konnte nicht geladen werden: ${error.message}`;
    node.hidden = false;
});
