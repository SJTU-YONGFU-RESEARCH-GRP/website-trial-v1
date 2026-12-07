import { createHash } from "node:crypto";
import { constants } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import type { AcgCellgenIdentity } from "../../../shared/contracts/acgCellgen.ts";

/** Read an administrator-pinned metadata asset; its exact bytes bind physical conventions. */
export async function loadAcgNativeProfile(filename:string,identity:AcgCellgenIdentity):Promise<{nativeProfileSha256:string;referenceScale:number;substrate:string}> {
 if(!path.isAbsolute(filename) || await fs.realpath(filename)!==filename)throw new Error("Profile path must be a canonical server-owned file");
 const handle=await fs.open(filename,constants.O_RDONLY|constants.O_NOFOLLOW);let bytes:Buffer;
 try{const before=await handle.stat();if(!before.isFile() || before.size<=0 || before.size>1024*1024)throw new Error("Invalid native profile file");bytes=await handle.readFile();const after=await handle.stat();if(bytes.length!==before.size || after.size!==before.size || after.mtimeMs!==before.mtimeMs || after.ctimeMs!==before.ctimeMs)throw new Error("Native profile changed during read");}finally{await handle.close();}
 const digest=createHash("sha256").update(bytes).digest("hex");if(digest!==identity.nativeProfileSha256)throw new Error("Native profile hash differs from workflow identity");
 const value:unknown=JSON.parse(bytes.toString("utf8"));
 if(!value || typeof value!=="object" || Array.isArray(value))throw new Error("Invalid native profile metadata");
 const data=value as Record<string,unknown>;
 if(data.schemaVersion!=="acg.native-profile.v1" || data.profile!==identity.profile || typeof data.referenceScale!=="number" || !Number.isFinite(data.referenceScale) || data.referenceScale<=0 || typeof data.substrate!=="string" || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(data.substrate))throw new Error("Invalid native profile physical conventions");
 return {nativeProfileSha256:digest,referenceScale:data.referenceScale,substrate:data.substrate};
}
