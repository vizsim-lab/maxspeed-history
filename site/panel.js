// The side panel: network switch, legend, area picker and the change table.

import { changedKm, formatDate, formatKm, formatKmNumber, formatShortDate, sparkline, stepParts } from './timeline.js';

// Legend swatch mirrors the mark: a short line, dashed where the map dashes it; with
// `over`, dashes of that colour on top, as a conditional limit is drawn.
export function swatch(color, dash, over = null) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'legend-color');
    svg.setAttribute('viewBox', '0 0 18 6');
    svg.setAttribute('aria-hidden', 'true');
    const line = (stroke, dashes) => {
        const l = document.createElementNS('http://www.w3.org/2000/svg', 'line');
        l.setAttribute('x1', '0');
        l.setAttribute('x2', '18');
        l.setAttribute('y1', '3');
        l.setAttribute('y2', '3');
        l.setAttribute('stroke', stroke);
        l.setAttribute('stroke-width', '3');
        if (Array.isArray(dashes)) l.setAttribute('stroke-dasharray', dashes.map((d) => d * 3).join(' '));
        svg.appendChild(l);
    };
    line(color, over ? null : dash);
    if (over) line(over, dash);
    return svg;
}

// The road networks: all roads, or one network. `onChange(id)`, 'all' for all.
export function bindNetworkSwitch(networks, current, onChange) {
    const holder = document.getElementById('network-switch');
    const options = [{ id: 'all', label: 'Alle' }, ...networks.map((n) => ({ id: n.id, label: n.label }))];
    const buttons = options.map(({ id, label }) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'legend-chip';
        button.setAttribute('role', 'radio');
        button.dataset.network = id;
        button.textContent = label;
        button.addEventListener('click', () => {
            for (const b of buttons) b.setAttribute('aria-checked', String(b === button));
            onChange(id);
        });
        holder.appendChild(button);
        return button;
    });
    for (const b of buttons) b.setAttribute('aria-checked', String(b.dataset.network === current));
}

// One row per speed class, top to bottom as legend.json lists them. Clicking a
// row hides the class; `onToggle(rowId, visible)` does the hiding on the map.
// `rows`: [{ id, label, color, dash?, over? }].
export function buildLegend(holder, rows, snapshots, onToggle) {
    const zeros = snapshots.map(() => 0);
    const items = [];
    let current = snapshots.length - 1;

    for (const r of rows) {
        const row = document.createElement('button');
        row.type = 'button';
        row.className = 'legend-item';
        row.setAttribute('role', 'switch');
        row.setAttribute('aria-checked', 'true');

        const text = document.createElement('span');
        text.className = 'legend-label';
        text.textContent = r.label;

        const sparkHolder = document.createElement('span');
        sparkHolder.className = 'legend-spark-holder';
        const value = document.createElement('span');
        value.className = 'count-badge';

        row.append(swatch(r.color, r.dash, r.over), text, sparkHolder, value);
        row.addEventListener('click', () => {
            const next = row.getAttribute('aria-checked') !== 'true';
            row.setAttribute('aria-checked', String(next));
            onToggle(r.id, next);
        });
        holder.appendChild(row);
        items.push({ row, r, value, sparkHolder, spark: null, km: zeros });
    }

    const legend = {
        // km per snapshot for every row, for the area and networks now selected.
        setData(kmByRow) {
            for (const item of items) {
                item.km = kmByRow.get(item.r.id) ?? zeros;
                item.spark = sparkline(item.km, item.r.over ?? item.r.color);
                item.sparkHolder.replaceChildren(item.spark.node);
            }
            legend.update(current);
        },
        update(index) {
            current = index;
            for (const item of items) {
                if (!item.spark) continue;
                item.spark.mark(index);
                item.value.textContent = formatKmNumber(item.km[index]);
                item.row.title = `${item.r.label}: ${formatKm(item.km[index])} am ${formatDate(snapshots[index].date)}`;
            }
        },
    };
    return legend;
}

// The timeline's table view: total km per snapshot, and the km changed in OSM
// since the one before where the build has them (areas.js, activityOf). The total
// is headed "gesamt", or "Auswahl" while categories are hidden.
export function createTable(snapshots) {
    const table = document.getElementById('tl-table');
    const tbody = table.querySelector('tbody');
    const head = table.querySelector('thead tr');
    const th = (text) => {
        const node = document.createElement('th');
        node.textContent = text;
        return node;
    };
    return {
        setValues(totals, steps = [], totalLabel = 'gesamt') {
            const withSteps = steps.some(Boolean);
            head.replaceChildren(th('Stand'), th(totalLabel), ...(withSteps ? [th('in OSM geändert')] : []));
            tbody.replaceChildren();
            snapshots.forEach((snapshot, i) => {
                const tr = document.createElement('tr');
                const date = document.createElement('td');
                date.textContent = formatShortDate(snapshot.date);
                const km = document.createElement('td');
                km.textContent = formatKm(totals[i]);
                tr.append(date, km);
                if (withSteps) {
                    const step = steps[i];
                    const changed = document.createElement('td');
                    changed.textContent = step ? formatKm(changedKm(step)) : '–';
                    // As in the timeline's tooltip.
                    if (step) changed.title = `in km: ${stepParts(step, totals[i] - totals[i - 1]).join(', ')}`;
                    tr.append(changed);
                }
                tbody.appendChild(tr);
            });
        },
    };
}

function formatDelta(value) {
    const rounded = Math.abs(value) < 10 ? Math.round(value * 10) / 10 : Math.round(value);
    if (rounded === 0) return '±0';
    return `${rounded > 0 ? '+' : '−'}${formatKmNumber(Math.abs(rounded))}`;
}

// What changed in the selected area between two snapshots, per speed class
// (`rows`, with `kmOf(rowId)` the class's km on the networks shown). Rows without
// any km at either date are left out; the sum covers all of them. Hidden classes
// (`hidden`, their ids) are neither listed nor summed.
export function renderChanges(rows, kmOf, snapshots, fromIndex, toIndex, hidden = new Set()) {
    const table = document.getElementById('change-table');
    const cell = (tag, text, cls) => {
        const node = document.createElement(tag);
        node.textContent = text;
        if (cls) node.className = cls;
        return node;
    };

    const headRow = document.createElement('tr');
    headRow.append(
        cell('th', 'km je Tempolimit'),
        cell('th', formatShortDate(snapshots[fromIndex].date), 'num'),
        cell('th', formatShortDate(snapshots[toIndex].date), 'num'),
        cell('th', 'Differenz', 'num'),
    );
    table.querySelector('thead').replaceChildren(headRow);

    const body = table.querySelector('tbody');
    body.replaceChildren();
    let sumFrom = 0;
    let sumTo = 0;
    for (const r of rows) {
        if (hidden.has(r.id)) continue;
        const km = kmOf(r.id);
        const from = km?.[fromIndex] ?? 0;
        const to = km?.[toIndex] ?? 0;
        sumFrom += from;
        sumTo += to;
        if (from < 0.05 && to < 0.05) continue;
        const tr = document.createElement('tr');
        const name = document.createElement('td');
        name.className = 'change-name';
        name.append(swatch(r.color, r.dash), cell('span', r.label));
        const delta = cell('td', formatDelta(to - from), 'num');
        if (Math.abs(to - from) < 0.05) delta.classList.add('is-zero');
        tr.append(name, cell('td', formatKmNumber(from), 'num'), cell('td', formatKmNumber(to), 'num'), delta);
        body.appendChild(tr);
    }
    const total = document.createElement('tr');
    total.append(cell('td', 'Summe'), cell('td', formatKmNumber(sumFrom), 'num'),
        cell('td', formatKmNumber(sumTo), 'num'), cell('td', formatDelta(sumTo - sumFrom), 'num'));
    table.querySelector('tfoot').replaceChildren(total);
}

// The "from" date of the change table.
export function fillChangeFrom(snapshots, onChange) {
    const select = document.getElementById('change-from');
    snapshots.forEach((s, i) => {
        const option = document.createElement('option');
        option.value = String(i);
        option.textContent = formatShortDate(s.date);
        select.appendChild(option);
    });
    select.value = '0';
    select.addEventListener('change', () => onChange(Number(select.value)));
    return () => Number(select.value);
}

export function describeArea(area, areas) {
    const info = document.getElementById('area-info');
    const km2 = `${area.km2.toLocaleString('de-DE', { maximumFractionDigits: 1 })} km²`;
    if (area.level === 'Ortsteil') {
        const parent = areas.get(area.parent);
        info.textContent = `Ortsteil${parent && parent.slug !== 'berlin' ? ` im Bezirk ${parent.name}` : ''} · ${km2}`;
    } else if (area.level === 'Bezirk') {
        info.textContent = `Bezirk · ${km2}`;
    } else if (!area.parent) {
        info.textContent = `innerhalb der ${area.level === 'Staat' ? 'Bundesgrenze' : 'Landesgrenze'} · ${km2}`;
    } else {
        const parent = areas.get(area.parent);
        info.textContent = `${area.level}${parent?.parent ? ` · ${parent.name}` : ''} · ${km2}`;
    }
}

// Most of the wait when zooming is the basemap, so the indicator follows the
// map's own load state rather than our source (as in vizsim/bikeneat).
export function bindLoadingIndicator(map) {
    const node = document.getElementById('loading');
    let timer = null;
    let idle = true;
    const show = () => {
        idle = false;
        if (timer !== null || node.classList.contains('is-visible')) return;
        timer = window.setTimeout(() => {
            timer = null;
            if (!idle) node.classList.add('is-visible');
        }, 250);
    };
    const hide = () => {
        idle = true;
        if (timer !== null) window.clearTimeout(timer);
        timer = null;
        node.classList.remove('is-visible');
    };
    map.on('movestart', show);
    map.on('dataloading', show);
    map.on('idle', hide);
}
