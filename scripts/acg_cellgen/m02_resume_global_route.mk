# Use the same ORFS launcher, metrics, and log finalization as do-5_1_grt.
.PHONY: m02-resume-global-route
m02-resume-global-route: $(OBJECTS_DIR)/copyright.txt
	"$(SCRIPTS_DIR)/flow.sh" 5_1_grt "$(M02_RESUME_SCRIPT_STEM)"
