import { validNfetVth0Scale } from '../../../shared/contracts/acgCellgen';
import type { AcgExperimentalSubmission, AcgExperimentalSubmissionResult } from '../../../shared/contracts/acgCellgen';

type Draft = Omit<AcgExperimentalSubmission, 'idempotencyKey'>;
/** Retain an unresolved request across network errors and page refresh, scoped to its authenticated owner. */
export class ExperimentalSubmission {
  private pending: AcgExperimentalSubmission | null = null;
  private inFlight: Promise<AcgExperimentalSubmissionResult> | null = null;
  private readonly storageKey: string;
  constructor(ownerId: string, private readonly send: (request: AcgExperimentalSubmission) => Promise<AcgExperimentalSubmissionResult>, private readonly storage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>, catalogSha256?: string) {
    this.storageKey = `dtco-experimental-unresolved:${ownerId}` + (catalogSha256 ? `:${catalogSha256}` : '');
    try {
      const value = JSON.parse(storage?.getItem(this.storageKey) ?? 'null');
      const cell=value?.cellName,arrangement=value?.txArrangement;
      const explicitCell=(cell==='sky130_inverter'&&arrangement==='fold')||(cell==='sky130_fd_sc_hd__nand2_2'&&['fold','interdigit'].includes(arrangement)&&value.cellHeightTracks===9);
      const legacy=cell===undefined&&arrangement===undefined;
      const hasPins=value?.pinAccessCount!==undefined||value?.pinOffsetPhase!==undefined;
      const pinsValid=!hasPins||explicitCell&&[1,2].includes(value.pinAccessCount)&&[0,1].includes(value.pinOffsetPhase);
      if (value && (legacy||explicitCell)&&pinsValid&&[7,9].includes(value.cellHeightTracks)&&validNfetVth0Scale(value.nfetVth0Scale)&&typeof value.idempotencyKey==='string'&&/^[a-zA-Z0-9-]{12,128}$/.test(value.idempotencyKey)) this.pending={cellHeightTracks:value.cellHeightTracks,nfetVth0Scale:value.nfetVth0Scale,idempotencyKey:value.idempotencyKey,...(explicitCell?{cellName:cell,txArrangement:arrangement}:{}),...(hasPins?{pinAccessCount:value.pinAccessCount,pinOffsetPhase:value.pinOffsetPhase}:{})};
    } catch { /* Storage may be unavailable; retain retries in memory. */ }
  }
  submit(draft: Draft): Promise<AcgExperimentalSubmissionResult> {
    if (this.inFlight) return this.inFlight;
    if (!this.pending || this.pending.cellHeightTracks !== draft.cellHeightTracks || this.pending.nfetVth0Scale !== draft.nfetVth0Scale || this.pending.cellName !== draft.cellName || this.pending.txArrangement !== draft.txArrangement || this.pending.pinAccessCount !== draft.pinAccessCount || this.pending.pinOffsetPhase !== draft.pinOffsetPhase) this.pending = { ...draft, idempotencyKey: crypto.randomUUID() };
    try { this.storage?.setItem(this.storageKey, JSON.stringify(this.pending)); } catch { /* In-memory retry remains available. */ }
    const request = this.pending;
    this.inFlight = Promise.resolve().then(() => this.send(request)).then(result => {
      this.pending = null;
      try { this.storage?.removeItem(this.storageKey); } catch { /* Accepted request is already recorded by the server. */ }
      return result;
    }).finally(() => { this.inFlight = null; });
    return this.inFlight;
  }
}
