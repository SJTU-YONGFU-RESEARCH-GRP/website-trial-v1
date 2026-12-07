import fs from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';

export async function exportLibrary(assembly, destination) {
  const manifestBytes = await verifiedFile(assembly.manifest);
  const manifest = JSON.parse(manifestBytes);
  if (assembly.status !== 'constructed' || manifest.status !== 'constructed' ||
      manifest.schemaVersion !== 'acg.research-library-assembly.v1') {
    throw new Error('Expected a constructed research library');
  }
  const files = { liberty: 'merged.lib', lef: 'merged.lef', commonGds: 'common.gds', masterList: 'masters.json' };
  const stage = await fs.mkdtemp(destination + '.staging-');
  try {
    for (const [role, name] of Object.entries(files)) {
      const binding = manifest.outputs[role];
      if (!isDeepStrictEqual(binding, assembly[role])) throw new Error('Assembly binding differs for ' + role);
      const bytes = await verifiedFile(binding, 64 * 1024 * 1024);
      if (role === 'masterList' && !isDeepStrictEqual(JSON.parse(bytes), manifest.requiredMasters)) {
        throw new Error('Exported master list differs from the assembly');
      }
      await fs.writeFile(path.join(stage, name), bytes);
    }
    await fs.writeFile(path.join(stage, 'library-manifest.json'), manifestBytes);
    await fs.writeFile(path.join(stage, 'merged-library-manifest.json'), await verifiedFile(manifest.libraryManifest));
    await fs.writeFile(path.join(stage, 'gds-manifest.json'), await verifiedFile(manifest.gdsManifest));
    try {
      await fs.rename(stage, destination);
    } catch (error) {
      if (!['ENOTEMPTY','EEXIST'].includes(error.code)) throw error;
      for (const name of await fs.readdir(stage)) {
        const existing = path.join(destination, name);
        if (!(await fs.lstat(existing)).isFile() ||
            !(await fs.readFile(existing)).equals(await fs.readFile(path.join(stage, name)))) {
          throw new Error('Existing export differs from the selected library: ' + name);
        }
      }
    }
  } finally {
    await fs.rm(stage, {recursive: true, force: true});
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  if (process.argv.length !== 3) throw new Error('Expected one library directory');
  const directory = path.resolve(process.argv[2]);
  const receipt = JSON.parse(await fs.readFile(path.join(directory, 'receipt.json'), 'utf8'));
  if (receipt.preparation.status !== 'constructed') throw new Error('Incomplete library preparation');
  await exportLibrary(receipt.preparation.assembly, path.join(directory, 'export'));
}
