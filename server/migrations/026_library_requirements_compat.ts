/** Add columns missing in early 025 installations, preserving their rows. */
export const migration026={version:26,name:'library_requirements_compat',sql:'',columns:{
 acg_library_preparations:{assembly_json:'TEXT'},
 acg_library_preparation_items:{actual_master:'TEXT',binding_json:'TEXT'}
}} as const;
