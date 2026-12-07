#!/usr/bin/env node
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import { loadAcgExperimentalCatalog, catalogCellIdentity } from '../../server/modules/acgCellgen/experimentalCatalog.ts';

const V5 = '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5';
const p = `${V5}/experimental-catalog.json`;
const sha = createHash('sha256').update(fs.readFileSync(p)).digest('hex');
const catalog = await loadAcgExperimentalCatalog({ path: p, sha256: sha }, '/usr/bin/podman');
const canonical = (v) => Array.isArray(v) ? `[${v.map(canonical).join(',')}]` : v && typeof v === 'object' ? `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canonical(v[k])}`).join(',')}}` : JSON.stringify(v);
const excluded = ["netlist", "generationConfig", "lefProfile", "derivativeProducer", "derivativeRequest", "parentGds", "parentNetlist", "parentLef", "layerMapSource"];
for (const cell of ['ibex_inv_9t', 'ibex_tiehi_9t', 'ibex_tielo_9t']) {
  const { identity } = catalogCellIdentity(catalog, cell, 9, 1, 'fold', 1, 0);
  const filtered = Object.fromEntries(Object.entries(identity.sourceHashes).filter(([key]) => !excluded.includes(key)));
  const signature = canonical({ profile: identity.profile, variables: identity.variables, imageDigest: identity.imageDigest, controls: identity.controls, sourceHashes: filtered });
  console.log(cell, 'sig', createHash('sha256').update(signature).digest('hex').slice(0, 16));
  console.log('  imageDigest', identity.imageDigest, 'profile', identity.profile, 'variables', JSON.stringify(identity.variables), 'controls', JSON.stringify(identity.controls));
  console.log('  keys', Object.keys(filtered));
}
