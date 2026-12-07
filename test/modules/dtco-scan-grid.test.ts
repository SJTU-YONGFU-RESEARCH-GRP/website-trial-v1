import { describe, it, expect, vi } from "vitest";
import { validateDtcoScan, type DtcoScanLock } from "../../shared/contracts/dtcoScan.ts";
import { scanPhysicalPointKey } from "../../server/modules/dtco/scanLibcharRuntime.ts";
import { scanStageCacheKey } from "../../server/modules/dtco/scanIdentity.ts";
vi.mock("../../src/hooks/usePlotlyChart", () => ({ usePlotlyChart: () => ({ current: null }) }));
import { completeScan } from "../../src/pages/dtco/DtcoScanResults";

const h = "a".repeat(64);
// Synthetic test axes; these do not choose the pending production width correction.
const lock: DtcoScanLock = {
  version:1, widthStepUm:0.21, lengthStepUm:0.05, source:{ref:"synthetic",hash:h},
  bounds:{widthUm:{min:0.21,max:2.31},lengthUm:{min:0.15,max:0.35}},
  defaultAxes:{widthsUm:Array.from({length:11},(_,i)=>(i+1)*0.21),lengthsUm:Array.from({length:5},(_,i)=>(i+3)*0.05)},
  normalizedClockPeriodNs:1,variables:[{name:"W_nmos",parameterSource:"geometry"},{name:"L_nmos",parameterSource:"geometry"}],
};
describe("independent locked geometry grids", () => {
  it("validates and expands 55 points by three seeds and presents completeness", () => {
    const result=validateDtcoScan(lock,{seeds:[0,1,2]});
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.value.points).toHaveLength(165);
    expect(completeScan(result.value.points.map((point,i)=>({...point,id:String(i),status:"succeeded"})))).toBe(true);
    expect(scanPhysicalPointKey(0.21,0.15,lock)).toBe("w1_l3");
    expect(scanPhysicalPointKey(0.42,0.15,lock)).toBe("w2_l3");
    expect(scanPhysicalPointKey(0.42,0.15000000000000002,lock)).toBe("w2_l3");
  });
  it("rejects missing, invalid, and off-grid steps and preserves distinct cache identities", () => {
    for (const invalid of [{...lock,lengthStepUm:undefined},{...lock,widthStepUm:0},{...lock,lengthStepUm:NaN},{...lock,defaultAxes:{...lock.defaultAxes,lengthsUm:[0.16,...lock.defaultAxes.lengthsUm.slice(1)]}}])
      expect(validateDtcoScan(invalid,{seeds:[0,1,2]}).ok).toBe(false);
    const base={lock,ownerId:"owner",stage:"S1-iv" as const,geometry:{widthUm:.21,lengthUm:.15},sourceHash:h,modelHash:h,toolHash:h,parentHashes:[]};
    expect(scanStageCacheKey(base)).not.toBe(scanStageCacheKey({...base,geometry:{widthUm:.42,lengthUm:.15}}));
    expect(scanStageCacheKey(base)).toBe(scanStageCacheKey({...base,geometry:{widthUm:.21,lengthUm:.15000000000000002}}));
    expect(()=>scanPhysicalPointKey(.21,.16,lock)).toThrow();
  });
});
