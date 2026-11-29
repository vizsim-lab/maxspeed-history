// Configuration for the maxspeed-history map.

const base = new URL('./', window.location.href);
const LOCAL = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);
const params = new URLSearchParams(window.location.search);

// The region the page shows: Berlin. Locally ?region= shows another one built into
// site/data/.
const asked = params.get('region');
export const REGION_SLUG = LOCAL && asked && /^[a-z-]+$/.test(asked) ? asked : 'berlin';

// The data lies next to the page, on GitHub Pages as locally (the workflows deploy
// site/ with the current build in it; scripts/serve.py serves the same layout).
export const DATA_BASE = new URL(`data/${REGION_SLUG}/`, base).href;

// The one file that changes: it names the current build (pipeline/builds.py).
export const TIMELINE_URL = new URL('timeline.json', DATA_BASE).href;

// Everything else is in that build's folder, which never changes once published:
// a browser cannot combine tiles and popup data of two builds.
const buildFile = (build, name) => new URL(`builds/${build}/${name}`, DATA_BASE).href;
// MapLibre Tiles in three archives (pipeline/tiles.py): details, overview, and far
// out (a large region whole, without the shortest lines).
export const tilesURL = (build) => `pmtiles://${buildFile(build, 'tiles.pmtiles')}`;
export const overviewTilesURL = (build) => `pmtiles://${buildFile(build, 'tiles_lo.pmtiles')}`;
export const farTilesURL = (build) => `pmtiles://${buildFile(build, 'tiles_far.pmtiles')}`;
export const TILE_ENCODING = 'mlt';
// The popup's dates, read per line on click (pipeline/versions.py, write_spans).
export const spansURL = (build) => buildFile(build, 'spans.bin');

// Speed classes, road networks and their colours: the same file the pipeline
// classifies and counts with (pipeline/legend.py).
export const LEGEND_URL = new URL('legend.json', base).href;

export const SOURCE_ID = 'history';
export const OVERVIEW_SOURCE_ID = 'history-lo';
export const FAR_SOURCE_ID = 'history-far';
export const LAYER_PREFIX = 'ms-';
export const HOVER_LAYER_ID = 'ms-hover';

// Three layers (pipeline/tiles.py): every version with its id and tags from z12,
// below that a merged overview without ids, and below z9 the same without short
// lines and directions. Lines can be hovered and clicked from DETAIL_MINZOOM on.
export const SOURCE_LAYER = 'maxspeed';
export const OVERVIEW_SOURCE_LAYER = 'maxspeed_lo';
export const FAR_SOURCE_LAYER = 'maxspeed_far';
export const DETAIL_MINZOOM = 12;
export const OVERVIEW_MINZOOM = 9;

export const BASEMAP_STYLE = 'https://tiles.openfreemap.org/styles/positron';

// The attribution names OpenStreetMap once, for basemap and data alike, and in the
// control itself, so it stays when the lines or the basemap are switched off. The
// sources only add what is theirs; the basemap's own credit, which names
// OpenStreetMap again, is replaced.
const link = (href, text) => `<a href="${href}" target="_blank" rel="noopener">${text}</a>`;
export const ATTRIBUTION = [
    link('https://maplibre.org/', 'MapLibre'),
    link('https://www.openstreetmap.org/copyright', '© OpenStreetMap-Mitwirkende'),
];
export const DATA_ATTRIBUTION = link('https://github.com/vizsim-lab/maxspeed-history', 'maxspeed-history');
export const BASEMAP_ATTRIBUTION = `${link('https://openfreemap.org', 'OpenFreeMap')} ${link('https://www.openmaptiles.org/', '© OpenMapTiles')}`;

// Where the map starts. Lines are drawn from z9 on (far out, z5 to 8, for a large
// region).
const VIEWS = {
    berlin: { center: [13.4050, 52.5100], zoom: 11, minZoom: 9 },
    germany: { center: [10.45, 51.16], zoom: 9, minZoom: 5 },
    saarland: { center: [6.95, 49.38], zoom: 10, minZoom: 8 },
};
export const initialMapConfig = { ...(VIEWS[REGION_SLUG] ?? VIEWS.berlin), maxZoom: 18 };

// Hover highlight, drawn as a wide blurred halo beneath the lines so their colour
// stays readable on top of it (as in vizsim/bikeneat and radinfra-history).
export const hoverStyle = {
    color: '#1d4ed8',
    opacity: 0.35,
    width: ['interpolate', ['linear'], ['zoom'], 10, 6, 14, 10, 18, 18],
};

// Per network: line width, and how far a direction with a limit of its own is
// drawn to its side ([zoom, px]). A positive line-offset is to the right of the
// line direction; the geometry keeps the OSM way direction, and in right-hand
// traffic the forward direction drives on the right: 'r' positive, 'l' negative.
// The widths follow vizsim/unfallkarte's maxspeed layers.
export const NETWORK_STYLE = {
    h: {
        width: ['interpolate', ['linear'], ['zoom'], 9, 1.2, 12, 2.4, 15, 3, 17, 3.5, 18, 6, 20, 10],
        offset: [[9, 0.6], [12, 1.2], [15, 1.6], [17, 2], [18, 3.2], [20, 5.2]],
    },
    n: {
        width: ['interpolate', ['linear'], ['zoom'], 9, 0.45, 12, 1, 14, 1.8, 17, 2.2, 18, 3.5, 20, 6],
        offset: [[9, 0.25], [12, 0.6], [14, 1], [17, 1.2], [18, 2], [20, 3.2]],
    },
};

// The areas (pipeline/areas.py): an index for the search, their numbers in bundles
// (one per Kreis), their boundaries as tiles, and the region's outline.
export const areasIndexURL = (build) => buildFile(build, 'areas/index.json');
export const areaBundleURL = (build, bundle) => buildFile(build, `areas/${bundle}.json`);
export const areasTilesURL = (build) => `pmtiles://${buildFile(build, 'areas.pmtiles')}`;
export const outlineURL = (build) => buildFile(build, 'outline.geojson');

// Periods in which an area's curve mostly shows a change of mapping, not of the
// streets, checked by hand; drawn as a faint band in the timeline while that area
// or one inside it is picked: { slug: [{ from, to, label, short }] }.
export const AREA_NOTES = {};

// Version history of a way, more readable than osm.org's own list.
export const DEEP_HISTORY_URL = (wayId) => `https://osmlab.github.io/osm-deep-history/#/way/${wayId}`;

// The same place in vizsim's Unfallkarte, with its layer of today's speed limits
// (permalink v2: map=<zoom>/<lat>/<lng>, l=s).
export const unfallkarteURL = ({ zoom, lat, lng }) =>
    `https://vizsim.de/unfallkarte/?v=2&map=${zoom.toFixed(2)}/${lat.toFixed(5)}/${lng.toFixed(5)}&l=s`;

// Time between two snapshots while playing. A step never starts before the
// previous one is drawn, so on a slow device playing just gets slower.
export const PLAY_INTERVAL_MS = 900;

// Applying a date re-filters every loaded tile in the workers. While the timeline
// is dragged or a key held down, the map takes the newest date once the input
// rests for TIME_SETTLE_MS, and at least every TIME_MAX_WAIT_MS while it keeps
// moving. The readout, legend and chart follow the pointer without delay.
export const TIME_SETTLE_MS = 120;
export const TIME_MAX_WAIT_MS = 450;

// Before the hover halo follows the pointer. Long enough that sweeping across the
// map does not light up every line on the way, short enough not to feel late.
export const HOVER_DELAY_MS = 80;

// The ?t= parameter is written after the date has rested this long; browsers
// throttle history.replaceState when it is called on every drag step.
export const URL_DEBOUNCE_MS = 400;
