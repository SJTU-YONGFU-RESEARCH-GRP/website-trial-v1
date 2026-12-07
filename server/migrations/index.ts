import { migration001 } from "./001_initial.ts";
import { migration002 } from "./002_cancellation.ts";
import { migration003 } from "./003_acg.ts";

import { migration004 } from "./004_dtco.ts";

import { migration005 } from "./005_dtco_optimization.ts";

import { migration006 } from "./006_dtco_pipeline.ts";

import { migration007 } from "./007_scan_results.ts";

import { migration008 } from "./008_scan.ts";

import { migration009 } from "./009_worker_fence.ts";

import { migration010 } from "./010_acg_cell_registry.ts";

import { migration011 } from "./011_acg_bridge_outcomes.ts";

import { migration012 } from "./012_acg_cellgen_workflow.ts";

import { migration013 } from "./013_acg_paired_ibex.ts";

import { migration014 } from "./014_acg_paired_staged.ts";

import { migration015 } from "./015_acg_staged_final.ts";

import { migration016 } from "./016_staged_enrollment_compat.ts";

import { migration017 } from "./017_staged_schema_compat.ts";

import { migration018 } from "./018_staged_submission_binding.ts";

import { migration019 } from "./019_acg_candidates.ts";

import { migration020 } from "./020_staged_candidate_binding.ts";

import { migration021 } from "./021_candidate_qualification.ts";

import { migration022 } from "./022_site_pdn_jobs.ts";

import { migration023 } from "./023_acg_interaction_submissions.ts";

import { migration024 } from "./024_acg_interaction_automation.ts";

import { migration025 } from "./025_acg_library_preparation.ts";

import { migration026 } from "./026_library_requirements_compat.ts";

import { migration027 } from "./027_library_settings_compat.ts";

import { migration028 } from "./028_library_preparation_retry.ts";

export const migrations = [migration001, migration002, migration003, migration004, migration005, migration006, migration007, migration008, migration009, migration010, migration011, migration012, migration013, migration014, migration015, migration016, migration017, migration018, migration019, migration020, migration021, migration022, migration023, migration024, migration025, migration026, migration027, migration028] as const;
