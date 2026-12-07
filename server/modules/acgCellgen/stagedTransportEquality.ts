import { isDeepStrictEqual } from 'node:util';

/** Compare authenticated JSON values without depending on object key order. */
export const transportValuesEqual = (left: unknown, right: unknown): boolean => isDeepStrictEqual(left, right);
