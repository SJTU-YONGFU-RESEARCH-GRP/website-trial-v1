export interface DtcoSampledLayout {
  id: string;
  point: string;
  candidate?: string;
  bufferGrid?: { sha256: string; loadFf: number[]; inputSlewPs?: number[] };
  routingPolicy?: 'default' | 'full-capacity' | 'full-capacity-clock-met2' | 'standard-clock';
  peerFailure?: { stage: 'grt' | 'route' | 'finish'; type: string; seconds?: number; congestion?: { code: 'GRT-0116'; totalOverflow?: number } };
  seed: number;
  branch: 'official' | 'research';
  stage: 'finish' | 'global-route';
  metrics?: { maxFrequencyMHz: number; powerW: number; areaUm2: number };
  previewUrl: string;
  downloadUrl: string;
  comparisonUrl?: string;
}
