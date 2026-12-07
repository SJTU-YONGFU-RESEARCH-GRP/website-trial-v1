/** Retained single-inverter experiment; deliberately independent of chip PPA. */
export interface AcgCellInteractionMetric {
  metric: string; state: string; unit: 's'|'J'|'F'|'W';
  points: {height:7|9; nfetVth0Scale:.95|1.05; repeat:0|1; direct:number; independent:number}[];
  contrasts: {repeat:0|1; direct:number; independent:number; relativeDisagreement:number; oppositeSigns:boolean}[];
  exactRepeat: boolean;
}
export interface AcgCellInteraction {
  id:string; title:string; scope:'single-inverter-analytical-distributed-rc'; receiptSha256:string;
  supplyVolts:1.8; temperatureC:25; inputSlewSeconds:number; outputLoadFarads:number;
  pointComparisons:80; maxPointRelativeDifference:number; maxPointIndependentRelativeDifference:number; metrics:AcgCellInteractionMetric[];
  repeatStatus:'exact-numerical-repeat'; interactionValidation:'unresolved'; wholeChipInteraction:'pending';
  layouts:{height:7|9;sha256:string;downloadUrl:string;previewUrl:string}[];
  notice:string; artifacts:{role:'receipt'|'summary'|'report';sha256:string;downloadUrl:string}[];
}
export interface AcgCellInteractionCatalog {available:boolean;entries:AcgCellInteraction[];reason?:string}
