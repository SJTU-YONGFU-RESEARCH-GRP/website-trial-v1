export const migration028={version:28,name:'library_preparation_retry',sql:'',columns:{
 acg_library_preparations:{retry_used:'INTEGER NOT NULL DEFAULT 0 CHECK(retry_used IN (0,1))'}
}} as const;
