# Requirement Traceability

Every requirement in SRS v1.0 (77) and the proposed v1.1 additions (6), with the code that implements it, the evidence that verifies it, and its status on 9 Dec 2026.

Paths are relative to `src/smart_pc_diag/`; tests are in `tests/unit/` unless marked `VM`, which refers to [`vm-test-plan.md`](vm-test-plan.md).

**Status**
- ✅ **Verified**: implemented, covered by automated tests, and where relevant seen working on real Windows.
- 🟦 **Awaiting VM run**: implemented and unit-tested with fakes; the real-Windows check in the VM test plan has not been run yet.
- 🟡 **Partial**: part of the requirement is not implemented yet (reason given).
- ⬜ **Open**: not implemented.

"Seen on Windows" means seen on the team lead's own Windows PC during development; only read-only features and dry runs were run there.

## Scanning (3.1)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-SCN-001 | `application/scan_coordinator.py`, `presentation/cli.py` | `test_scan_coordinator.py::test_categories_run_in_parallel_and_are_recorded`; seen on Windows | ✅ |
| FR-SCN-002 | same, `--category` | `test_cli.py::test_scan_runs_selected_categories_and_records` | ✅ |
| FR-SCN-003 | `collection/disk.py`, `diagnosis/finding_builder.py` | `test_collectors.py::test_disk_volumes_temp_smart_and_events`, `test_diagnosis.py::test_low_disk_space`; seen on Windows (C: 11–14 % → Warning) | ✅ |
| FR-SCN-004 | `collection/disk.py` | `test_disk_smart_access_denied_marks_incomplete`, `test_smart_failure_is_critical_and_report_only`; SMART read as administrator on Windows | ✅ |
| FR-SCN-005 | `collection/disk.py`, `windows/event_log.py` | `test_disk_and_ntfs_events_become_separate_findings`, `test_event_query_script_filters_by_provider_id_and_level` | ✅ |
| FR-SCN-006 | `collection/drivers.py`, `knowledge/error_codes.py` | `test_driver_problem_devices_with_meaning_and_version`, `test_device_problem_codes` | ✅ |
| FR-SCN-007 | `collection/drivers.py` | `test_driver_events_grouped_by_provider_and_id`; event 7026 found on Windows | ✅ |
| FR-SCN-008 | `collection/processes.py`, `windows/desktop.py` | `test_process_thresholds_hung_and_crashes`; VM R4 | 🟦 |
| FR-SCN-009 | `collection/processes.py` | `test_cpu_percent_is_share_of_total_cpu`, `test_process_exactly_at_threshold_is_not_flagged` | ✅ |
| FR-SCN-010 | `collection/network.py` | `test_network_adapter_gateway_and_dns_checks`, `test_apipa_and_dead_gateway`; seen on Windows | ✅ |
| FR-SCN-011 | `collection/network.py`, `windows/icmp.py` | `test_network_apipa_and_dead_gateway`; router answered on Windows | ✅ |
| FR-SCN-012 | `collection/dns_probe.py` | `test_dns_probe.py` (fake DNS server on 127.0.0.1); seen on Windows | ✅ |
| FR-SCN-013 | `application/scan_coordinator.py` | `test_cancel_keeps_finished_categories`, `test_run_blocking_turns_ctrl_c_into_cancelled` (D: progress lines) | ✅ |
| FR-SCN-014 | read-only adapters; WMI accepts SELECT only | `test_collectors_contain_no_modifying_calls`, `test_wmi_client_refuses_anything_but_select`; VM R1 | 🟦 |

## Diagnosis (3.2)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-DIA-001 | `common/models.py`, `diagnosis/finding_builder.py` | `test_models.py`, `test_every_finding_meets_the_explanation_and_catalogue_rules` | ✅ |
| FR-DIA-002 | `diagnosis/rule_engine.py`, `data/rules.json` | `test_srs_example_display_reset_then_crash_within_10_minutes`, `test_events_too_far_apart_are_not_correlated` | ✅ |
| FR-DIA-003 | `diagnosis/rules.py` | `test_bundled_rules_load_cleanly`; rules work in the packaged exe | ✅ |
| FR-DIA-004 | `diagnosis/rule_engine.py::rank` | `test_rank_by_severity_then_evidence_count` | ✅ |
| FR-DIA-005 | `Finding.report_only`, finding builder | `test_low_disk_space` (nothing to clean → report-only) | ✅ |

## Remediation and undo (3.3)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-REM-001 | `application/fix_invoker.py` | `test_declining_leaves_target_unchanged`; VM F1 | 🟦 |
| FR-REM-002 | each command's `preview`, `--dry-run` | `test_dry_run_changes_and_records_nothing`; VM F2 | 🟦 |
| FR-REM-003 | `FixInvoker._run`, `ActionRepository.save_snapshot` | `test_snapshot_failure_cancels_before_any_change` | ✅ |
| FR-REM-004 | each command's `verify` | `test_fixes.py` (every fix), `test_apply_then_undo_restores_saved_state` | ✅ |
| FR-REM-005 | `FixInvoker._roll_back` | `test_failed_verification_rolls_back`, `test_test_hook_forces_rollback`; VM F4 | 🟦 |
| FR-REM-006 | `FixInvoker.undo`, `undo` command | `test_apply_then_undo_restores_saved_state`; VM F3 | 🟦 |
| FR-REM-007 | `common/catalogue.py`, `describe_preview` | `test_prompt_states_class_and_undo_before_asking` | ✅ |
| FR-REM-008 | `FixInvoker._run`, `windows/restore_point.py` | `test_driver_fix_cancelled_without_restore_point`, `test_restore_point_skipped_by_windows_counts_as_failure`; VM F8 | 🟦 |
| FR-REM-009 | `remediation/fixes/disk.py` | `test_dsk01_moves_only_old_files_inside_temp_and_undo_brings_them_back` (real files); VM F9 | 🟦 |
| FR-REM-010 | `application/operation_lock.py` | `test_only_one_change_at_a_time`, `test_lock_is_released_after_use` | ✅ |
| FR-REM-011 | `remediation/fixes/*` (all eight) | `test_every_catalogue_fix_has_exactly_one_command`, `test_fixes.py`; VM F3, F9–F11 (D) | 🟦 |

## Audit log and history (3.4)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-LOG-001 | `audit/journal.py`, `audit/actions.py` | `test_every_step_is_in_the_audit_journal`, `test_create_and_transition_records_audit_events` | ✅ |
| FR-LOG-002 | `FixInvoker._finding_and_command`, scan output | `test_failed_fix_hidden_for_same_target_only`, `test_scan_output_explains_a_hidden_fix`; VM F6 | ✅ |
| FR-LOG-003 | `application/history_service.py` | `test_history_filters`, `test_history_lists_and_filters` | ✅ |
| FR-LOG-004 | database triggers, no edit/delete methods | `test_audit_events_cannot_be_edited_or_deleted`, `test_journal_has_no_edit_or_delete_methods` (I) | ✅ |
| FR-LOG-005 | `ActionRepository.purge_before`, `purge` command | `test_purge_deletes_only_old_entries_and_keeps_undo_failed`, `test_purge_rolls_back_completely_on_error` | ✅ |

## Interface and reporting (3.5)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-UI-001 | `presentation/cli.py` | `test_cli.py`; seen on Windows (D) | ✅ |
| FR-UI-002 | `application/report_service.py`, `presentation/reports.py` | `test_json_report_round_trips`, `test_report_command_writes_files` | ✅ |
| FR-UI-003 | `presentation/reports.py::render_html` | `test_html_report_is_offline_escaped_and_not_colour_only`; VM R6 | ✅ |
| FR-UI-004 | `presentation/gui/` (Findings page with Apply per finding; Repair Center and Scan History with Undo) | `tests/gui/test_gui.py` (offscreen); demonstration on Windows still to do (D) | 🟦 |
| FR-UI-005 | `ExitCode` in `presentation/cli.py` | `test_scan_exit_code_1_when_a_warning_is_found`, `test_invalid_arguments_exit_2` | ✅ |

## Error handling (3.6)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-ERR-001 | `ScanCoordinator._run_one`, collectors | `test_crash_timeout_and_missing_collector_make_scan_incomplete`; seen on Windows (SMART as standard user) | ✅ |
| FR-ERR-002 | `FixInvoker._with_timeout` | `test_error_during_fix_rolls_back`, `test_timeout_rolls_back` | ✅ |
| FR-ERR-003 | `manual_recovery` on every command | `test_failed_rollback_gives_manual_steps_and_keeps_snapshot`, `test_manual_recovery_steps_exist_for_every_fix` | ✅ |
| FR-ERR-004 | `Database.is_writable`, invoker, CLI | `test_unwritable_audit_log_blocks_fixes`, `test_scan_still_runs_when_audit_log_unavailable` | ✅ |
| FR-ERR-005 | `FixInvoker.recover`, `cli.start_up` | `test_interrupted_fix_is_offered_for_undo_and_accepting_restores`; VM F5 | 🟦 |
| FR-ERR-006 | `diagnosis/rules.py` | `test_invalid_rule_is_skipped_others_still_load` (9 cases) | ✅ |

## Authorization (3.7)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-AUT-001 | only fixes check rights | seen on Windows as standard user; VM R3 | ✅ |
| FR-AUT-002 | `FixInvoker.apply` | `test_standard_user_cannot_apply_admin_fix_and_nothing_changes`; VM F7 | 🟦 |
| FR-AUT-003 | `_needs_admin` stored in the snapshot | `test_undo_needs_the_same_rights_as_the_fix` | ✅ |
| FR-AUT-004 | `EndNotRespondingProcess.needs_admin`, FIX-DSK-01 | `test_prc01_end_and_restart_with_same_arguments`, `test_prc01_other_users_process_needs_admin...` | ✅ |

## Non-functional

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| NFR-PER-001 | async coordinator | full scan about 10–12 s seen on Windows; VM R2 (10 runs, 90th percentile) | 🟦 |
| NFR-PER-002 | async collectors | single category 0.6–10 s seen on Windows; VM R2 | 🟦 |
| NFR-PER-003 | — | VM R2 (`measure_performance.py`) | 🟦 |
| NFR-PER-004 | indexes on `action_records` | `test_history_query_over_10000_entries_is_under_one_second` (0.03 s) | ✅ |
| NFR-PER-005 | read-only `preview` | `test_dry_run_changes_and_records_nothing` (< 3 s); VM F2 | ✅ |
| NFR-SEC-001 | network collector, `dns_probe.py`, opt-in `update-kb` | (I) only gateway ICMP, DNS queries, and the v1.1 opt-in download | ✅ |
| NFR-SEC-002 | data folder `%ProgramData%\SmartPCDiag` (`config.py`) | (I) folder correct; restricting its permissions is not done yet (D10, needs an installer step) | 🟡 |
| NFR-SEC-003 | `remediation/fixes/disk.py` | `test_dsk01_...` (a link into "Documents" is not followed; contents never read) | ✅ |
| NFR-SEC-004 | `config.py`, `diagnosis/rules.py` (installation folder only) | (I); bundled inside the exe | ✅ |
| NFR-USA-001 | finding builder | `test_every_finding_meets_the_explanation_and_catalogue_rules` | ✅ |
| NFR-USA-002 | CLI help, README | (D) needs 5 first-time student users | ⬜ |
| NFR-USA-003 | `describe_preview` | `test_prompt_states_class_and_undo_before_asking` | ✅ |
| NFR-USA-004 | `gui/theme.py` colours; keyboard shortcuts and focus | `test_text_colours_meet_wcag_aa_contrast`, `test_pages_open_with_keyboard_shortcuts_and_controls_take_focus` | ✅ |
| NFR-REL-001 | `verify_undo` on every reversible fix | `test_fixes.py` undo round trips; VM F3, F9 with `state_snapshot.py` | 🟦 |
| NFR-REL-002 | top-level handler in `cli.main` | whole suite; no unhandled exception | ✅ |
| NFR-REL-003 | WAL, `synchronous=FULL`, transactions | `test_file_database_uses_wal_and_passes_integrity`, `test_transaction_rolls_back_everything_on_error`; VM F12 (20 power-offs) | 🟦 |
| NFR-REL-004 | `NetworkData.offline` | `test_network_offline_is_reported_not_failed`, `test_offline_is_info_only`; VM R5 | ✅ |
| NFR-MNT-001 | package layout | `test_architecture.py` | ✅ |
| NFR-MNT-002 | `remediation/registry.py` | `test_every_catalogue_fix_has_exactly_one_command` | ✅ |
| NFR-MNT-003 | fakes for all Windows calls | coverage: audit 91–100 %, diagnosis 94–100 %, remediation 87–100 %; `fail_under = 70` | ✅ |
| NFR-MNT-004 | `.flake8`, CI workflow | flake8 reports 0 errors | ✅ |
| NFR-SCL-001 | `rule_engine.py` | `test_200_rules_against_1000_findings_under_2_seconds` (0.03 s) | ✅ |
| NFR-POR-001 | Python 3.11+, Windows APIs | tests pass on the team lead's Windows PC; Windows 10 22H2 VM run pending | 🟦 |
| NFR-POR-002 | `pyproject.toml` | `pip install .` in a clean environment | ✅ |
| NFR-POR-003 | event IDs, numeric codes, IcmpSendEcho, exit codes | (I); VM R7 on a non-English Windows | 🟦 |
| NFR-LEG-001 | `THIRD_PARTY_LICENSES.md` | (I) | ✅ |
| NFR-LEG-002 | README, first-run notice | `test_first_run_notice_shown_once` | ✅ |

## Proposed in SRS v1.1 (docs/srs-amendments.md)

| ID | Implemented in | Verified by | Status |
|---|---|---|---|
| FR-KB-001 | `knowledge/scraper.py`, `update-kb` | `test_scrape_downloads_pages_concurrently_and_reports_failures` (fake site); VM R8 | 🟦 |
| FR-KB-002 | `knowledge/error_codes.py` | `test_valid_cache_wins_and_damaged_cache_is_ignored` | ✅ |
| FR-KB-003 | `update_cache` | `test_too_few_codes_keep_the_existing_cache` | ✅ |
| FR-API-001 | `presentation/api_server.py`, `serve` | `test_api_endpoints` (real HTTP) | ✅ |
| FR-API-002 | GET only, loopback, Host check | `test_api_is_read_only`, `test_api_refuses_non_local_host_header` | ✅ |
| NFR-POR-004 | `packaging/` (PyInstaller), CI workflow | the same build recipe was checked on Linux; the Windows .exe is built by `build_exe.bat` or CI | 🟦 |

## Totals (SRS v1.0, 77 requirements)

| Status | Count |
|---|---|
| ✅ Verified | 56 |
| 🟦 Awaiting VM run or demonstration | 19 |
| 🟡 Partial | 1 (NFR-SEC-002) |
| ⬜ Open | 1 (NFR-USA-002 user study) |
