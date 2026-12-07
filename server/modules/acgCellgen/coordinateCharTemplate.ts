import { validNfetVth0Scale } from './contracts.ts';
import type { GenerationSource } from './generationInputs.ts';

export interface DeclaredCharTemplates {
  bridgeTemplate: GenerationSource;
  coordinateTemplates?: Partial<Record<string, GenerationSource>>;
}

/** A measured request applies only to the model coordinate it was prepared for. */
export function declaredCharTemplate(bindings: DeclaredCharTemplates, scale: number): GenerationSource {
  if (scale === 1) return bindings.bridgeTemplate;
  const request = validNfetVth0Scale(scale) ? bindings.coordinateTemplates?.[String(scale)] : undefined;
  if (!request) throw new Error('Missing measured characterization request for threshold scale ' + scale);
  return request;
}
