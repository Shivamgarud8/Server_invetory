/** Saved diagram layouts from 2.1.0 named service boxes `svc:{app}|{part}|{server}|{env}`.
 *  3.0.0 adds the client: `svc:{app}|{part}|{server}|{env}|{client or -}`. This maps an old saved id to the
 *  new id when exactly one generated service box matches, so positions, names, colours and manual
 *  connections saved before the upgrade are kept. */

interface GenNode { id: string; data: { kind: string; client?: string | null } }

export function legacyServiceIds(generated: GenNode[]): Map<string, string> {
  const found = new Map<string, string | null>();
  for (const n of generated) {
    if (n.data.kind !== "service" || !n.id.startsWith("svc:")) continue;
    const suffix = `|${n.data.client ?? "-"}`;
    if (!n.id.endsWith(suffix)) continue;
    const old = n.id.slice(0, -suffix.length);
    found.set(old, found.has(old) ? null : n.id); // null = several clients match: leave it alone
  }
  const out = new Map<string, string>();
  for (const [old, id] of found) if (id) out.set(old, id);
  return out;
}

/** Returns a function that gives the current id for a saved id (unchanged when it still exists or has no match). */
export function idUpgrader(generated: GenNode[]): (id: string) => string {
  const current = new Set(generated.map((n) => n.id));
  const legacy = legacyServiceIds(generated);
  return (id) => (current.has(id) ? id : legacy.get(id) ?? id);
}
