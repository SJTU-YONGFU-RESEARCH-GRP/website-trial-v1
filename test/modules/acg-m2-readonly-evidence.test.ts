import {describe,it,expect} from 'vitest';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {DatabaseSync} from 'node:sqlite';
import {summarizeEvidence,openReadOnly,repeatChecks,validateInput} from '../../scripts/verify-m2-evidence.ts';
describe('read-only M2 retained evidence summary (host fixtures, no native qualification)',()=>{
 it('rejects null, arrays, misspelled keys and malformed selectors',()=>{
  for(const v of [null,[],{repeet:{}},{repeat:{}},{repeat:{candidateId:'c',firstRunId:'r',extra:true}}])expect(()=>validateInput(v)).toThrow();
 });
 it('missing selectors remain not evaluated, including native golden',async()=>{
  const result=await summarizeEvidence({});
  expect(result.status).toBe('NOT_EVALUATED');
  expect(result.nativeExecuted).toBe(false);
  expect(result.wholeChipQualified).toBe(false);
  expect(Object.values(result.checks).every(c=>c.status==='NOT_EVALUATED')).toBe(true);
 });
 it('does not accept status strings without actual exact comparison',()=>{
  const row={status:'completed',reproducibility:'verified',comparison:null};
  expect(repeatChecks(row as never).sevenKpiRepeat.status).toBe('NOT_EVALUATED');
  expect(repeatChecks(null).pairedPublications.status).toBe('FAIL');
  expect(repeatChecks({...row,status:'failed'} as never).sevenKpiRepeat.status).toBe('FAIL');
 });
 it('requires real reader context instead of accepting an input result blob',async()=>{
  await expect(summarizeEvidence({repeat:{candidateId:'candidate',firstRunId:'run'}})).rejects.toThrow('required');
 });
 it('malformed golden refs fail bindings without executing native',async()=>{
  const result=await summarizeEvidence({golden:{receipt:{path:'/missing',sha256:'bad'},trust:{path:'/missing',sha256:'bad'}}});
  expect(result.status).toBe('FAIL');expect(result.checks.goldenRetainedBindings.status).toBe('FAIL');
  expect(result.checks.goldenNative.status).toBe('NOT_EVALUATED');expect(result.nativeExecuted).toBe(false);
 });
 it('opens a real existing SQLite database read-only and creates no storage directories',async()=>{
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'m2-readonly-'));
  const dbPath=path.join(root,'source.sqlite'),storageRoot=path.join(root,'storage');
  await fs.mkdir(storageRoot);const db=new DatabaseSync(dbPath);
  db.exec('CREATE TABLE retained(value TEXT); INSERT INTO retained VALUES ("preserve")'.replace('"preserve"',"'preserve'"));db.close();
  const before=await fs.readFile(dbPath),context=await openReadOnly({database:dbPath,storageRoot});
  try{
   expect(context.repos.database.sqlite.prepare('SELECT * FROM retained').all()).toHaveLength(1);
   expect(()=>context.repos.database.sqlite.exec('DELETE FROM retained')).toThrow();
   expect(()=>context.repos.database.transaction(()=>true)).toThrow('cannot write');
   expect(await fs.readdir(storageRoot)).toEqual([]);
   await expect(context.storage.resolveExisting('../escape')).rejects.toThrow();
  }finally{context.close();}
  expect(await fs.readFile(dbPath)).toEqual(before);
  await fs.rm(root,{recursive:true,force:true});
 });
});
