// The legend as the page uses it: speed classes (the rows), road networks, and the
// categories the numbers count by (a class on one network: h30, n50), read from
// legend.json, the file the pipeline classifies and counts with
// (pipeline/legend.py).

// What the popup and the readouts call the ways a limit is given (pipeline/maxspeed.py, Limit.src).
export const SOURCE_LABELS = {
    sign: 'Verkehrszeichen',
    zone: 'Zone (z. B. Tempo-30-Zone)',
    urban: 'innerorts, ohne Schild (DE:urban)',
    rural: 'außerorts, ohne Schild (DE:rural)',
    motorway: 'Autobahn (DE:motorway)',
    living_street: 'verkehrsberuhigter Bereich',
    bicycle_road: 'Fahrradstraße',
};

// The limit as tagged (Limit.value), for people.
export function formatLimit(value, src) {
    if (src === 'unparsed') return `nicht lesbar: „${value}“`;
    if (!value) return 'keine Angabe in OSM';
    if (/^\d+$/.test(value)) return `${value} km/h`;
    return { walk: 'Schrittgeschwindigkeit', none: 'kein Tempolimit', signals: 'wechselnd (Anzeige)' }[value] ?? value;
}

export function readLegend(data, categoryIds) {
    const classes = data.classes.map((c, rank) => ({ ...c, rank }));
    const classById = new Map(classes.map((c) => [c.id, c]));
    const networks = data.networks;
    const netById = new Map(networks.map((n) => [n.id, n]));

    const split = (category) => {
        for (const n of networks) {
            const rest = String(category ?? '').slice(n.id.length);
            if (String(category ?? '').startsWith(n.id) && classById.has(rest)) return [n.id, rest];
        }
        return [null, null];
    };

    // The categories in the order the numbers have them (the timeline's groups).
    const groups = categoryIds.map((id) => {
        const [net, cls] = split(id);
        const c = classById.get(cls);
        return { id, net, cls, color: c?.color ?? '#999999', label: c?.label ?? id };
    }).filter((g) => g.net);
    const byClass = new Map(classes.map((c) => [c.id, groups.filter((g) => g.cls === c.id)]));

    return {
        classes,
        networks,
        groups,
        conditional: data.conditional ?? { label: 'bedingt', dash: [1.2, 1.2] },
        classOf: (category) => split(category)[1],
        netOf: (category) => split(category)[0],
        classLabel: (cls) => classById.get(cls)?.label ?? cls,
        netLabel: (net) => netById.get(net)?.label ?? net,
        netSingular: (net) => netById.get(net)?.singular ?? netById.get(net)?.label ?? net,
        colorOf: (cls) => classById.get(cls)?.color ?? '#999999',
        // The categories of a class, or of a network.
        groupsOfClass: (cls) => byClass.get(cls) ?? [],
        groupsOfNet: (net) => groups.filter((g) => g.net === net),
        // Expressions: the colour of a feature's category, of its conditional class,
        // and its rank for drawing order (keine Angabe at the bottom).
        categoryColor: () => ['match', ['get', 'category'], ...groups.flatMap((g) => [g.id, g.color]), '#999999'],
        conditionalColor: () => ['match', ['coalesce', ['get', 'cc'], ''],
            ...classes.flatMap((c) => [c.id, c.color]), '#999999'],
        sortKey: () => ['match', ['get', 'category'],
            ...groups.flatMap((g) => [g.id, g.cls === 'unk' ? 0 : classes.length - classById.get(g.cls).rank]), 0],
    };
}
