import { verifiedFile } from './diagnosticConfig.ts';
import type { Reference } from './experimentalCatalog.ts';

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

function contacts(net: string, ox: number, oy: number) {
  const found = new Set<string>();
  for (const line of net.split('\n')) {
    if (!/^\s*(?:\+ ROUTED|NEW) met1 /.test(line)) continue;
    let x = NaN, y = NaN;
    for (const match of line.matchAll(/\( (\d+|\*) (\d+|\*)( 0)? \)/g)) {
      if (match[1] !== '*') x = Number(match[1]);
      if (match[2] !== '*') y = Number(match[2]);
      if (match[3] || /^ M1M2_PR\b/.test(line.slice(match.index! + match[0].length))) {
        found.add(JSON.stringify([x - ox, y - oy]));
      }
    }
  }
  return found;
}

type RouteCase = {layout:Reference; database:Reference; route:Reference; openChecks:Reference[]};

export async function verifyDualRoutedAccess(ref:Reference, master:string, gds:string, lef:string, pins:string[], phase=1) {
  const receipt = JSON.parse((await verifiedFile(ref)).toString());
  const source = JSON.parse((await verifiedFile(receipt.source)).toString());
  const signals = [...pins].sort();
  if (source.count !== 2 || ![0,1].includes(phase) || source.phase !== phase || source.gds.sha256 !== gds || source.lef.sha256 !== lef ||
      !same(Object.keys(source.centersNm).sort(),signals) || !same(Object.keys(receipt.coveredCentersNm).sort(),signals) ||
      !signals.every(pin => same(source.centersNm[pin],receipt.coveredCentersNm[pin])))
    throw Error('Dual-access source differs from cell geometry');
  const abstract = (await verifiedFile(source.lef)).toString();
  if (!abstract.split('\n').includes('MACRO '+master)) throw Error('Dual-access master differs');
  const coverage = new Map(signals.map(pin => [pin,new Set<string>()]));
  for (const item of Object.values(receipt.cases) as RouteCase[]) {
    const design = (await verifiedFile(item.layout)).toString();
    const placement = /^\s*- (\w+) (\w+) \+ FIXED \( (\d+) (\d+) \) N ;/m.exec(design);
    const log = (await verifiedFile(item.route)).toString();
    if (placement?.[2] !== master || [...log.matchAll(/Number of violations = (\d+)/g)].at(-1)?.[1] !== '0')
      throw Error('Dual-access route failed physical verification');
    await verifiedFile(item.database);
    if (item.openChecks.length !== signals.length) throw Error('Missing dual-access open controls');
    for (const [i,pin] of signals.entries()) {
      if (!(await verifiedFile(item.openChecks[i]!)).toString().split('\n').includes('Detected open signal '+pin))
        throw Error('Missing open control for '+pin);
      const start = '- '+pin+' ( PIN '+pin+' ) ( '+placement![1]+' '+pin+' ) + USE SIGNAL';
      const parts = design.split(start);
      if (parts.length !== 2) throw Error('Missing routed net '+pin);
      const actual = contacts(parts[1]!.split(' ;')[0]!,Number(placement![3]),Number(placement![4]));
      for (const xy of source.centersNm[pin]) {
        if (!Array.isArray(xy) || xy.length !== 2 || !xy.every(Number.isSafeInteger) ||
            (xy[0]-230)%460 !== 0 || (xy[1]-170-340*phase)%680 !== 0) throw Error('Invalid dual-access coordinate');
        const key = JSON.stringify(xy);
        if (actual.has(key)) coverage.get(pin)!.add(key);
      }
    }
  }
  for (const pin of signals) {
    if (source.centersNm[pin].length !== 2 || coverage.get(pin)!.size !== 2)
      throw Error('Incomplete dual-access route coverage for '+pin);
  }
}
