"""Hosted-only rejection controls for the production HTTP/1 readiness identity helpers.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BOUNDS = Path("src/pool/identity.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("advance", "if turn == EXHAUSTED { return turn; }",
     "if turn >= EXHAUSTED - 1 { return turn; }"),
    ("advance", "    turn + 1\n}", "    turn\n}"),
    ("pack", "if index >= MAX_SLOTS { return None; }",
     "if index >= MAX_SLOTS - 1 { return None; }"),
    ("pack", "if turn == EXHAUSTED { return None; }",
     "if turn >= EXHAUSTED - 1 { return None; }"),
    ("pack", "if deferred { 2147483648u64 }", "if deferred { 1073741824u64 }"),
    ("pack", "(turn as u128) * 4294967296", "(turn as u128) * 4294967295"),
    ("same_turn", "if current == EXHAUSTED { return false; }",
     "if current >= EXHAUSTED - 1 { return false; }"),
    ("same_turn", "    current == reported\n}", "    current <= reported\n}"),
)
EQUIVALENT = ("if index >= MAX_SLOTS { return None; }",
              "if MAX_SLOTS <= index { return None; }")


def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    flags = ["--keep_going"] if negative else []
    command = [
        "bazel", "build", *flags,
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    return completed


# The pinned Rattle plain harness publishes its internal .verdict via
# RattlePublish. The verdict is not a top-level DefaultInfo output.
# Bazel 9.3.1 defaults to top-level cache downloads, so force both exact
# configured artifact names to be materialized (also for disk-cache hits).
NATIVE_DOWNLOAD = (
    "--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|fang[.]tests[.]test-list)$"
)


# Bazel may prefix diagnostic-like lines with ordinary numeric action progress.
# Do not let a prefixed line escape the canonical diagnostic/footer inventory.
LINE_PREFIX = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
ERROR_LINE = LINE_PREFIX + r"(?:INFO:[ \t]*)?error\b[^\n]*"
FOOTER = LINE_PREFIX + r"(?:INFO:[ \t]*)?found\b[^\n]*\berrors?\b[^\n]*$"
CRASH_LINE = LINE_PREFIX + (
    r"(?:INFO:[ \t]*)?(?:fatal\b|panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
    r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)"
)
# Keep the exact root test names in sorted order. Update the independent
# count in shard_gate.py when adding or removing a native test.
NATIVE_NAMES = (
    "fang::a_declared_body_meets_its_limit_before_the_budget",
    "fang::a_full_send_buffer_does_not_change_the_response",
    "fang::body_budget::a_growing_reservation_doubles_up_to_the_body_limit",
    "fang::body_budget::a_reservation_takes_exactly_what_is_left_and_a_refusal_takes_nothing",
    "fang::body_budget::a_step_never_passes_the_limit_or_the_largest_number",
    "fang::body_budget::every_short_history_keeps_the_ledger",
    "fang::body_budget::reservations_share_one_budget_and_return_it_once",
    "fang::body_budget::threads_never_hold_more_than_the_budget_together",
    "fang::body_budget_is_returned_when_a_request_fails",
    "fang::body_budget_refuses_a_body_that_does_not_fit_and_recovers",
    "fang::body_reader::a_reader_reports_why_a_body_ended_early",
    "fang::body_reader::a_reader_returns_a_complete_body_in_parts",
    "fang::body_reader::a_reader_returns_the_body_and_leaves_the_next_message",
    "fang::body_reader::chunked_reads_stop_at_the_limit_and_the_first_error",
    "fang::buffered_body_respects_both_slice_boundaries",
    "fang::buffered_transport_tests::buffered_transport_does_not_invoke_streaming_callbacks",
    "fang::buffered_transport_tests::buffered_transport_preserves_router_body_and_head_semantics",
    "fang::buffered_transport_tests::buffered_transport_rejects_invalid_counts_and_upgrade",
    "fang::buffered_transport_tests::buffered_transport_reports_only_the_handler_deadline",
    "fang::buffered_transport_tests::chunked_fills_preserve_the_body_and_following_request_at_the_limit",
    "fang::buffered_transport_tests::chunked_reservation_stops_before_the_first_unfunded_byte",
    "fang::buffered_transport_tests::fixed_stream_counts_payload_across_fragmented_writes",
    "fang::buffered_transport_tests::repeated_transport_does_not_dispatch_after_stop",
    "fang::buffered_transport_tests::repeated_transport_gives_each_exchange_empty_request_values",
    "fang::buffered_transport_tests::repeated_transport_gives_each_exchange_its_own_deadline",
    "fang::buffered_transport_tests::repeated_transport_preserves_pipeline_and_closes_at_limit",
    "fang::buffered_transport_tests::repeated_transport_rejects_unsupported_routes_and_pipeline",
    "fang::buffered_transport_tests::streaming_transport_handles_partial_io_and_a_terminal_producer",
    "fang::buffered_transport_tests::streaming_transport_rejects_bad_writes_and_never_terminates_a_failed_stream",
    "fang::closed_admission_after_write_preserves_response_with_kernel_tail",
    "fang::closed_admission_before_chunked_dispatch_leaves_next_request_unread",
    "fang::closed_admission_before_followup_body_read_leaves_body_suffix_unread",
    "fang::closed_admission_before_followup_head_refill_leaves_head_suffix_unread",
    "fang::complete_but_late_write_is_terminal_not_incomplete",
    "fang::complete_request_leaves_only_the_next_message_in_the_connection_buffer",
    "fang::context::tests::a_full_store_rejects_a_new_type_and_keeps_every_value",
    "fang::context::tests::an_empty_store_has_no_value",
    "fang::context::tests::replacement_in_a_full_store_changes_one_value",
    "fang::context::tests::replacement_leaves_room_for_the_last_type",
    "fang::cors::builder_rejects_invalid_and_conflicting_policies",
    "fang::cors::largest_accepted_preflight_fits_response_metadata",
    "fang::cors::list_values_are_bounded_including_separators",
    "fang::cors::origin_answer_needs_the_only_listed_origin",
    "fang::cors::origin_syntax_follows_browser_serialization",
    "fang::cors::requested_names_split_at_commas_and_skip_empty_members",
    "fang::deadline_includes_elapsed_time",
    "fang::held_open_peer_cannot_extend_terminal_drain",
    "fang::held_open_pipeline_stops_discard_at_exact_byte_ceiling",
    "fang::hpack::tests::appendix_c_integers_and_literals",
    "fang::hpack::tests::appendix_c_requests",
    "fang::hpack::tests::appendix_c_responses",
    "fang::hpack::tests::bounded_expansion_and_fragment_limits",
    "fang::hpack::tests::complete_and_partitioned_transitions_agree",
    "fang::hpack::tests::exact_decoded_list_limits",
    "fang::hpack::tests::exact_table_charge_order_and_fragment_boundary",
    "fang::hpack::tests::independent_encoder_all_octets_and_dynamic_reference",
    "fang::hpack::tests::literal_wire_prefix_uses_whole_case_insensitive_names",
    "fang::hpack::tests::malformed_integers_indexes_huffman_and_updates",
    "fang::hpack::tests::outbound_never_indexes_sensitive_fields",
    "fang::hpack::tests::partial_block_failure_discards_context_and_stays_poisoned",
    "fang::html::escapes_entities_and_preserves_other_utf8",
    "fang::html::every_ascii_byte_is_kept_or_spelled_as_its_entity",
    "fang::html::expansion_is_bounded_for_each_entity_width",
    "fang::html::invalid_utf8_is_rejected",
    "fang::html::output_is_bounded_by_body_limit",
    "fang::http2_fields::authority_is_genuinely_normalized_and_rejects_ambiguous_values",
    "fang::http2_fields::buffered_response_maps_status_headers_body_and_head",
    "fang::http2_fields::connect_and_options_asterisk_are_not_routed",
    "fang::http2_fields::expect_is_rejected_by_metadata_mapping_before_any_body_wait",
    "fang::http2_fields::hpack_request_maps_owned_metadata_body_and_authority",
    "fang::http2_fields::length_and_metadata_caps_are_independent",
    "fang::http2_fields::pseudoheaders_and_regular_fields_are_strict",
    "fang::http2_fields::response_fields_omit_length_only_when_trailers_delimit_stream",
    "fang::http2_fields::response_normally_forbidden_fields_are_filtered_defensively",
    "fang::http2_fields::selected_head_length_is_metadata_only",
    "fang::http2_fields::trailers_are_validated_without_reopening_request_metadata",
    "fang::http2_frame::concatenated_frames_and_partial_continuations",
    "fang::http2_frame::continuation_count_and_compressed_bytes_are_bounded",
    "fang::http2_frame::control_frames_at_every_split",
    "fang::http2_frame::data_headers_priority_and_unknown_frames_at_every_split",
    "fang::http2_frame::field_block_rejects_all_interleaved_types_and_wrong_stream",
    "fang::http2_frame::fixed_headers_reject_invalid_lengths_before_payload",
    "fang::http2_frame::frame_end_boundaries_preserve_exact_payload_and_output_tail",
    "fang::http2_frame::outbound_frames_match_independent_wire_bytes",
    "fang::http2_frame::payload_errors_scope_and_reserved_bits",
    "fang::http2_frame::preface_is_exact_at_every_split_and_preserves_tail",
    "fang::http2_frame::raw_header_numeric_widths_and_flag_mask_match_independent_wire_values",
    "fang::http2_frame::stream_error_preserves_exact_discard_boundary_and_data_accounting_metadata",
    "fang::http2_server::a_closing_connection_ends_at_the_deadline_at_the_byte_limit_or_with_its_peer",
    "fang::http2_server::a_new_connection_takes_a_free_slot_or_the_oldest_closing_one",
    "fang::http2_server::cancelled_waiting_work_reclaims_saturated_slots_but_not_dequeued_work",
    "fang::http2_server::http2_listener_configuration_and_generation_tokens_are_bounded",
    "fang::http2_session::absolute_stream_deadline_does_not_extend_on_data_progress",
    "fang::http2_session::cancelled_callback_retains_global_budget_until_completion_drops",
    "fang::http2_session::context_observes_cancellation_and_deadline_without_owning_socket",
    "fang::http2_session::data_during_early_rejection_restores_only_connection_credit",
    "fang::http2_session::early_response_is_included_in_goaway_before_or_after_first_write",
    "fang::http2_session::excess_stream_credit_is_fatal_only_while_receiving",
    "fang::http2_session::expect_is_answered_without_body_and_then_stream_cancelled",
    "fang::http2_session::foreign_and_replaced_session_completions_never_publish",
    "fang::http2_session::goaway_last_dispatched_and_new_headers_are_not_routed",
    "fang::http2_session::malformed_header_sequence_and_oversize_are_connection_bounded",
    "fang::http2_session::observed_clock_failure_latches_and_blocks_even_an_on_time_completion",
    "fang::http2_session::padded_data_stores_only_content_but_credits_full_wire_length",
    "fang::http2_session::pending_abort_consumes_continuation_without_second_reset",
    "fang::http2_session::preface_headers_data_router_and_partial_output_are_connected",
    "fang::http2_session::queued_work_cancelled_or_expired_before_callback_never_invokes_handler",
    "fang::http2_session::refused_stream_still_updates_hpack_context_for_later_admitted_stream",
    "fang::http2_session::remote_end_cancels_only_unwritten_stream_updates",
    "fang::http2_session::reset_after_partial_header_finishes_cursor_but_never_sends_body",
    "fang::http2_session::reset_after_trailing_header_start_finishes_selected_wire_only",
    "fang::http2_session::response_trailers_follow_body_and_are_not_flow_controlled",
    "fang::http2_session::stalled_stream_does_not_prevent_other_stream_data",
    "fang::http2_session::started_data_reset_finishes_cursor_without_refund",
    "fang::http2_session::unstarted_data_is_not_reused_after_setting_reduction",
    "fang::http2_session::unsupported_producer_is_discarded_on_worker_before_completion",
    "fang::http2_session::zero_credit_data_abuse_is_rate_bounded",
    "fang::http2_session::zero_peer_hpack_table_is_updated_at_every_response_block_start",
    "fang::http2_state::connection_and_stream_receive_credit_are_independent",
    "fang::http2_state::control_and_stream_rate_buckets_bound_abuse",
    "fang::http2_state::depleted_connection_blocks_other_streams_until_credit_arrives",
    "fang::http2_state::exhausted_stream_charges_only_the_connection_on_error",
    "fang::http2_state::first_settings_and_duplicate_settings_are_applied_in_wire_order",
    "fang::http2_state::goaway_freezes_last_processed_and_refuses_new_work",
    "fang::http2_state::headers_trailers_and_dispatch_lifecycle",
    "fang::http2_state::later_settings_in_the_same_frame_cannot_revive_a_refunded_selection",
    "fang::http2_state::padding_and_discard_credit_survive_stream_shutdown_once",
    "fang::http2_state::pending_headers_after_local_abort_discard_without_second_reset",
    "fang::http2_state::refundable_stream_bytes_count_towards_both_overflow_checks",
    "fang::http2_state::reserved_control_positions_cannot_be_consumed_by_normal_work",
    "fang::http2_state::scalar_admission_and_control_boundaries_keep_existing_owner_decisions",
    "fang::http2_state::scalar_bucket_clamps_refill_and_preserves_partial_token_and_backward_clock",
    "fang::http2_state::send_window_negative_zero_terminal_and_fair_stream_progress",
    "fang::http2_state::settings_ack_requires_a_completed_local_write",
    "fang::http2_state::settings_reduction_refunds_unstarted_data_before_any_write",
    "fang::http2_state::settings_reduction_tracks_updates_and_commit_across_stream_removal",
    "fang::http2_state::skipped_ids_cannot_open_but_raced_closed_frames_can_be_discarded",
    "fang::http2_state::streams_and_global_admission_are_bounded_and_monotonic",
    "fang::http2_state::unstarted_and_partial_selected_frames_have_distinct_reset_accounting",
    "fang::http2_state::window_overflow_error_scope_and_closed_updates",
    "fang::input_error::a_list_is_cut_only_past_the_exact_limit",
    "fang::input_error::a_long_list_keeps_the_first_errors_that_fit",
    "fang::input_error::collected_errors_are_bounded",
    "fang::input_error::first_errors_are_kept_in_order",
    "fang::input_error::only_rules_are_unprocessable",
    "fang::input_error::unusual_paths_are_escaped_or_refused",
    "fang::json::admission_arithmetic_never_wraps_or_spends_the_closer",
    "fang::json::corpus_strings_are_accepted_whole_as_names_and_values",
    "fang::json::depth_counts_empty_and_nonempty_containers",
    "fang::json::explicit_document_limits_and_quote_expansion",
    "fang::json::field_counts_root_occurrences_before_reporting_duplicates",
    "fang::json::field_matches_decoded_names_without_normalization",
    "fang::json::field_returns_only_the_requested_value",
    "fang::json::field_uses_existing_byte_and_depth_budgets",
    "fang::json::grammar_consumes_one_complete_value",
    "fang::json::integer_field_classifies_syntax_before_range",
    "fang::json::integer_field_covers_the_exact_range",
    "fang::json::integer_field_uses_unique_decoded_root_names",
    "fang::json::large_borrowed_field_retains_grammar_and_lookup_rules",
    "fang::json::maximum_document_bound_is_real_but_not_unlimited",
    "fang::json::plain_ascii_matches_scalar_rule_in_words_and_tail",
    "fang::json::quote_credit_matches_all_escape_widths_and_closer",
    "fang::json::skipping_a_string_stops_where_reading_it_does",
    "fang::json::string_round_trip_and_expansion_limits",
    "fang::json_record::array_rows_preserve_the_root_and_bound",
    "fang::json_record::checked_borrow_charges_destination_and_preserves_input",
    "fang::json_record::explicit_nested_writer_checks_parent_not_child_budget",
    "fang::json_record::explicit_writer_budget_covers_keys_values_commas_and_close",
    "fang::json_record::nested_actions_writers_preserve_dynamic_names_and_empty_objects",
    "fang::json_record::nested_output_keeps_the_document_limits",
    "fang::json_record::nested_rpc_writers_reserve_every_closer_after_escaping",
    "fang::json_record::nested_values_make_one_valid_document",
    "fang::json_record::numbers_are_written_without_loss",
    "fang::json_record::optional_integers_keep_the_errors_of_required_ones",
    "fang::json_record::record_error_responses_have_exact_status_and_body",
    "fang::json_record::record_errors_separate_missing_duplicate_and_wrong_fields",
    "fang::json_record::record_fields_decode_to_owned_values",
    "fang::json_record::reusable_quoted_strings_respect_both_limits_and_container_shape",
    "fang::json_record::single_buffer_matches_legacy_and_discards_large_storage",
    "fang::json_record::single_buffer_reserves_every_closer_and_rejects_partial_output",
    "fang::json_record::writer_keeps_order_and_reads_back",
    "fang::json_record::writer_limit_covers_the_complete_document",
    "fang::json_tree::borrowed_strings_equal_decoded_strings",
    "fang::json_tree::element_positions_survive_nested_and_empty_siblings",
    "fang::json_tree::empty_names_differ_from_the_whole_document",
    "fang::json_tree::explicit_tree_budget_retains_index_and_depth_limits",
    "fang::json_tree::lookup_reads_every_member_of_a_wide_object",
    "fang::json_tree::nested_errors_carry_the_path",
    "fang::json_tree::nested_values_are_read_by_name_and_position",
    "fang::json_tree::numbers_round_to_the_nearest_double",
    "fang::json_tree::tree_bounds_values_and_depth",
    "fang::mime::documented_extensions_ignore_ascii_case",
    "fang::mime::only_the_last_extension_is_considered",
    "fang::mime::unmatched_names_use_the_binary_fallback",
    "fang::only_a_followup_that_waits_spends_its_read_budget",
    "fang::only_a_response_that_waits_spends_its_write_budget",
    "fang::only_a_silent_client_that_announced_its_last_request_is_closed_at_once",
    "fang::pool::a_close_that_comes_with_a_request_frees_the_slot",
    "fang::pool::a_drain_waits_for_a_connection_that_returns_to_its_slot",
    "fang::pool::a_failed_wait_reaches_the_acceptor",
    "fang::pool::a_followup_that_arrives_in_time_waits_for_one_more_read_timeout",
    "fang::pool::a_new_connection_replaces_the_oldest_answered_one",
    "fang::pool::a_request_that_arrives_while_a_worker_owns_the_connection_is_reported_again",
    "fang::pool::a_reset_that_comes_with_a_request_frees_the_slot",
    "fang::pool::a_stop_ends_only_the_followups_that_have_not_arrived",
    "fang::pool::a_worker_looks_for_a_ready_report_before_it_rests",
    "fang::pool::adaptive_growth_rechecks_watcher_capacity",
    "fang::pool::adaptive_retires_only_uncalled_resting_workers",
    "fang::pool::an_incomplete_followup_ends_with_the_drain",
    "fang::pool::close_reaches_a_resting_worker",
    "fang::pool::completion::tests::actual_cancel_with_ready_payload_while_mailbox_lock_is_held",
    "fang::pool::completion::tests::actual_del_cancel_with_late_external_producer_retains_charge",
    "fang::pool::completion::tests::actual_eventfd_publication_before_registration_and_last_body_owner",
    "fang::pool::completion::tests::actual_pool_completion_failed_add_or_peer_mod_keeps_last_owner_charge",
    "fang::pool::completion::tests::actual_pool_completion_peer_reset_cancels_but_read_half_close_does_not",
    "fang::pool::completion::tests::actual_pool_completion_ready_busy_delete_failure_and_terminal_turn",
    "fang::pool::completion::tests::actual_pool_completion_stop_serializes_blocked_ready_and_claimed_publications",
    "fang::pool::completion::tests::busy_receiver_preserves_real_oneshot_wake_until_rearm",
    "fang::pool::completion::tests::owned_completion_checks_capacity_draft_and_cancellation",
    "fang::pool::completion::tests::producer_abandonment_rings_without_fake_ready_body",
    "fang::pool::completion::tests::protected_completion_redirect_and_challenge_are_single_use",
    "fang::pool::deferred_source_at_last_live_turn_retires_without_invoking_callback",
    "fang::pool::exhausted_slot_is_empty_but_never_reused",
    "fang::pool::extra_budget::tests::completion_reservation_is_atomic_across_count_bytes_nonce_and_stop",
    "fang::pool::extra_budget::tests::concurrent_mixed_kind_last_allowance_has_one_owner",
    "fang::pool::extra_budget::tests::concurrent_three_kinds_share_fixed_last_count_and_byte_admission",
    "fang::pool::extra_budget::tests::exact_issuer_move_and_forget_fail_closed",
    "fang::pool::extra_budget::tests::scalar_and_mixed_admission_exact_bounds",
    "fang::pool::extra_tests::a_connection_loses_its_registration_before_its_socket_closes",
    "fang::pool::extra_tests::actual_legacy_wait_and_upgrade_share_one_allowance_and_adaptive_has_no_defer",
    "fang::pool::extra_tests::failed_add_and_failed_arm_refund_and_remove_the_actual_wait_registration",
    "fang::pool::extra_tests::failed_reply_start_refunds_before_any_wait_is_published",
    "fang::pool::extra_tests::ready_and_cancel_orders_refund_once_and_callback_does_not_hold_wait_permit",
    "fang::pool::fatal_release_excludes_first_requests",
    "fang::pool::finishing_a_last_turn_does_not_store_a_linger_in_reusable_room",
    "fang::pool::graceful_release_excludes_first_requests",
    "fang::pool::idle_listener_hints_wake_once_and_never_claim_a_lease",
    "fang::pool::late_report_does_not_reach_the_next_connection_of_a_slot",
    "fang::pool::lingering_ends_at_the_time_and_byte_limits",
    "fang::pool::readiness_identity_preserves_the_raw_layout_and_refuses_exhaustion",
    "fang::pool::ready::binary::preflight_tests::chunked_excess_becomes_known_after_interim",
    "fang::pool::ready::binary::preflight_tests::denial_and_saturation_are_final_before_any_body_bytes",
    "fang::pool::ready::binary::preflight_tests::eager_fixed_prefix_waits_for_admission_and_is_echoed_once",
    "fang::pool::ready::binary::preflight_tests::expiry_during_pending_admission_and_disconnect_after_interim_cancel_the_lease",
    "fang::pool::ready::binary::preflight_tests::ordinary_listener_keeps_its_expect_rejection",
    "fang::pool::ready::binary::preflight_tests::unsupported_expectations_and_known_excess_skip_admission_and_close",
    "fang::pool::ready::binary::preflight_tests::waiting_fixed_then_eager_chunked_preserves_both_messages_and_sends_one_interim_each",
    "fang::pool::ready::binary::tests::cancelled_and_completed_signals_release_their_real_wake",
    "fang::pool::ready::binary::tests::one_owner_decodes_partial_consumption_and_suppresses_pipeline_after_binary_output",
    "fang::pool::requests_behind_a_full_buffer_are_served",
    "fang::pool::scheduled_check_covers_first_read_and_followup_wait",
    "fang::pool::suspend_refuses_before_reserving_the_terminal_turn",
    "fang::pool::workers_take_turns_only_while_more_are_busy_than_cpus",
    "fang::protocol::a_decided_head_refuses_further_bytes",
    "fang::protocol::a_refused_field_ends_the_head_at_its_line_and_an_unsupported_coding_at_the_empty_line",
    "fang::protocol::a_size_over_the_budget_is_malformed_when_the_rest_of_its_line_is",
    "fang::protocol::admitted_fields_keep_their_order_spelling_and_inner_whitespace",
    "fang::protocol::application_errors_have_fixed_redacted_wire_forms",
    "fang::protocol::application_statuses_have_exact_status_lines",
    "fang::protocol::attachment_filename_and_body_bounds",
    "fang::protocol::binary_headers::tests::binary_headers_bind_ranges_and_reject_poisoned_drafts",
    "fang::protocol::body_replacement_and_policy_invariants",
    "fang::protocol::both_ways_to_store_a_body_end_at_the_same_byte_with_the_same_payload",
    "fang::protocol::captures_remain_ranges_in_each_requests_path",
    "fang::protocol::checked_codes_accept_only_registered_unreserved_errors",
    "fang::protocol::chunk_data_byte_updates_body_and_remaining_together",
    "fang::protocol::chunk_line_and_aggregate_limits_include_wire_delimiters_only",
    "fang::protocol::chunk_payload_delimiter_resumes_between_cr_and_lf",
    "fang::protocol::chunk_sizes_and_delimiters_are_strict",
    "fang::protocol::compiled_and_exact_method_misses_are_distinct",
    "fang::protocol::compiled_dispatch_uses_only_complete_matches_in_precedence_order",
    "fang::protocol::completion_metadata_combined_bounds_and_final_status_wire",
    "fang::protocol::configured_cap_follows_head_validation_and_precedes_body_read",
    "fang::protocol::connect_is_a_field_name_and_a_field_needs_a_colon",
    "fang::protocol::connection_options_follow_version_and_all_field_lines",
    "fang::protocol::content_length_decode_caps_values_and_checks_every_byte",
    "fang::protocol::content_length_step_checks_syntax_even_after_the_limit",
    "fang::protocol::declared_length_reserves_no_more_than_the_default_cap",
    "fang::protocol::duplicate_fields_keep_spelling_order_and_only_trim_outer_spaces_and_tabs",
    "fang::protocol::every_byte_at_every_place_of_a_chunk_line_is_read_the_same_by_both_readers",
    "fang::protocol::every_head_of_up_to_three_fields_follows_the_framing_rules",
    "fang::protocol::every_non_delimiter_byte_is_checked_in_a_target_and_a_field_value",
    "fang::protocol::every_short_chunk_line_is_read_the_same_by_both_readers",
    "fang::protocol::every_short_run_of_line_bytes_follows_the_line_rules",
    "fang::protocol::explicit_json_request_limits_preserve_media_grammar_and_default",
    "fang::protocol::explicit_json_responses_preserve_body_status_and_head",
    "fang::protocol::field_value_bytes",
    "fang::protocol::fixed_response_bytes",
    "fang::protocol::form_body_rejects_invalid_pairs_without_partial_results",
    "fang::protocol::form_pairs_require_one_matching_media_type",
    "fang::protocol::framing_rules_follow_exact_field_names_in_any_letter_case",
    "fang::protocol::head_accepts_bounded_length_declarations",
    "fang::protocol::head_limits_count_every_byte",
    "fang::protocol::header_tests::borrowed_fields_follow_http2_mapping_and_omit_pseudo_fields",
    "fang::protocol::header_tests::borrowed_fields_preserve_http1_order_empty_values_and_duplicates",
    "fang::protocol::hex_digits_token_bytes_and_optional_whitespace_are_the_listed_ones",
    "fang::protocol::host_authority_is_bounded_and_unambiguous",
    "fang::protocol::html_and_binary_helpers_set_one_explicit_media_type",
    "fang::protocol::http1_request_cannot_attach_http2_trailers",
    "fang::protocol::indexed_json_keeps_alias_presence_and_duplicate_precedence",
    "fang::protocol::indexed_json_preserves_document_errors_after_index_exhaustion",
    "fang::protocol::indexed_json_validates_the_first_unindexed_member_and_all_its_parents",
    "fang::protocol::invalid_request_lines",
    "fang::protocol::json_response_preserves_spelling_and_reserves_media_type",
    "fang::protocol::json_string_response_limits_and_head",
    "fang::protocol::line_errors_preserve_a_recognized_head_method",
    "fang::protocol::malformed_words_and_truncated_escapes_fail_at_the_request_line",
    "fang::protocol::media_types_and_cookie_grammar",
    "fang::protocol::metadata_size_and_count_include_helper_fields",
    "fang::protocol::methods_and_field_names_accept_the_same_token_bytes",
    "fang::protocol::multipart::assembly_enforces_each_limit_at_its_boundary",
    "fang::protocol::multipart::boundary_accepts_token_and_quoted_forms",
    "fang::protocol::multipart::every_input_split_yields_the_same_parts",
    "fang::protocol::multipart::framing_rejects_ambiguous_delimiter_lines",
    "fang::protocol::multipart::part_heads_keep_untrusted_names_as_bytes",
    "fang::protocol::multipart::part_metadata_bounds_are_exact",
    "fang::protocol::multipart::stream::parser_buffers_stay_fixed_while_the_sink_receives_a_mebibyte",
    "fang::protocol::multipart::stream_tests::event_stream_limits_match_the_inclusive_buffered_limits",
    "fang::protocol::multipart::stream_tests::event_stream_matches_buffered_parts_across_splits_and_eof",
    "fang::protocol::multipart::stream_tests::excess_content_stops_delivery_before_the_delimiter_decides_error_precedence",
    "fang::protocol::multipart::stream_tests::rejected_event_cancels_the_stream_and_cannot_be_resumed",
    "fang::protocol::nosniff_requires_one_free_field_and_its_full_wire_size",
    "fang::protocol::parser_stops_at_the_first_complete_head",
    "fang::protocol::payload_prefix_stops_before_framing_at_every_split",
    "fang::protocol::percent_escapes_require_both_hex_digits_in_paths_and_queries",
    "fang::protocol::query_decoding_is_ordered_and_byte_oriented",
    "fang::protocol::query_limits_count_pairs_not_empty_segments",
    "fang::protocol::query_u64_converts_one_decoded_value",
    "fang::protocol::query_u64_distinguishes_failures_in_order",
    "fang::protocol::ranges::tests::byte_range_field_and_validator_limits_are_inclusive",
    "fang::protocol::ranges::tests::range_conditions_require_one_matching_strong_tag_and_get",
    "fang::protocol::ranges::tests::single_byte_ranges_clip_validate_and_saturate_decimal_offsets",
    "fang::protocol::raw_target_is_not_decoded_or_normalized",
    "fang::protocol::redirect_validates_path_separately_from_query",
    "fang::protocol::redirects_use_the_chosen_status_and_keep_location_checks",
    "fang::protocol::rejected_fields_and_framing",
    "fang::protocol::request_id_metadata_accounts_for_decimal_width",
    "fang::protocol::response_length_boundary",
    "fang::protocol::response_metadata_rejections_are_atomic",
    "fang::protocol::reusable_responses_are_self_delimited",
    "fang::protocol::selected_bytes_keep_their_length_on_head",
    "fang::protocol::statuses_without_content_frame_get_and_head_exactly",
    "fang::protocol::validators::entity_tag_ascii_subset",
    "fang::protocol::validators::if_none_match_validates_complete_list",
    "fang::protocol::validators::if_range_requires_strong_single_tag",
    "fang::protocol::validators::validator_fields_remain_bounded",
    "fang::protocol::vary_merges_one_name_within_metadata_limits",
    "fang::protocol::wrong_payload_delimiter_bytes_are_malformed_without_appending",
    "fang::readiness::a_full_close_keeps_the_tokens_of_other_registrations",
    "fang::readiness::a_lasting_registration_reports_every_arrival",
    "fang::readiness::a_registration_reports_once_until_it_is_armed_again",
    "fang::readiness::a_reschedule_does_not_consume_the_stop_signal",
    "fang::readiness::only_lasting_registrations_report_an_end",
    "fang::readiness::reusable_wake_remains_readable_across_drain_rearm_race",
    "fang::readiness::shutdown_wakes_multiple_listeners_and_outlives_each_wait",
    "fang::readiness::socket_calls_never_wait_or_raise_a_signal",
    "fang::readiness::writable_interest_is_one_shot_and_can_return_to_readability",
    "fang::referrer_policy::every_policy_has_its_specified_token",
    "fang::request_log::status_numbers_do_not_wrap_or_inspect_diagnostic_data",
    "fang::routing::aggregate_allow_boundary_counts_only_distinct_tokens",
    "fang::routing::completion_policy_follows_the_winning_route_even_on_refusal",
    "fang::routing::completion_route_without_fixed_capability_never_runs_producer",
    "fang::routing::each_optional_policy_alone_reaches_an_ordinary_response",
    "fang::routing::pattern_grammar_and_conflicts",
    "fang::server::a_completion_route_that_never_fits_stops_startup",
    "fang::server::accept_reports_invalid_descriptor_after_poll_hint",
    "fang::server::adaptive_growth_serves_more_waiting_handlers_than_minimum",
    "fang::server::completion_route_actual_wire_precedence_and_one_worker_progress",
    "fang::server::completion_timeout_holds_real_charge_until_external_owner_drops",
    "fang::server::configuration_rejects_out_of_range_limits",
    "fang::server::constant_arrivals_do_not_postpone_deadlines",
    "fang::server::deferred_socket_releases_the_only_worker_and_cancels_pending_on_stop",
    "fang::server::expanded_workers_keep_http_available_and_bound_stream_overload",
    "fang::server::fatal_accept_joins_waiting_workers",
    "fang::server::idle_admission_rechecks_accept_and_stop",
    "fang::server::invalid_adaptive_bounds_return_before_spawning",
    "fang::server::listen_backlog_bounds_and_errors",
    "fang::server::pending_connection_wakes_listener_poll",
    "fang::server::poll_answers_are_hints_or_errors",
    "fang::server::retry_only_pending_connection_accept_errors",
    "fang::server::shortage_pauses_admission_until_it_ends",
    "fang::server::spurious_poll_wake_backs_off_before_polling_again",
    "fang::server::stop_ends_a_shortage",
    "fang::server::teardown_serializes_listener_release_and_queued_dispatch",
    "fang::server::waits_share_one_count_and_hold_one_descriptor_each",
    "fang::server::websocket_upgrade_parks_sessions_and_preserves_http_capacity",
    "fang::sse::tests::a_reconnect_resumes_after_the_last_event_id",
    "fang::sse::tests::event_ids_are_bounded_and_charged_with_their_frame",
    "fang::sse::tests::expiry_peer_loss_and_stop_retire_parked_publishers",
    "fang::sse::tests::parked_events_share_one_driver_and_preserve_framing",
    "fang::stopped_idle_worker_does_not_start_a_followup_head_or_body_read",
    "fang::stream::nonreading_peer_fills_socket_then_releases_only_worker",
    "fang::stream_tests::client_observes_first_chunk_while_producer_is_gated",
    "fang::stream_tests::fixed_stream_wire_completion_is_independent_of_exchange_outcome",
    "fang::stream_tests::metadata_rejects_bodyless_or_unbounded_streams_before_dispatch",
    "fang::stream_tests::move_only_stream_owners_run_at_most_once_and_release_on_all_exits",
    "fang::stream_tests::positive_progress_renews_idle_only_before_both_deadlines",
    "fang::stream_tests::post_middleware_finishes_or_discards_stream_before_commit",
    "fang::stream_tests::terminal_streams_frame_only_complete_admitted_units",
    "fang::stream_tests::unsupported_suppressed_and_replaced_producers_never_run",
    "fang::terminal_drain_progress_does_not_restart_total_budget",
    "fang::terminal_response_survives_kernel_buffered_pipeline_tail",
    "fang::text_input::conversions_read_the_whole_value",
    "fang::text_input::lookup_counts_exact_names_in_order",
    "fang::text_input::repeated_names_are_refused_without_their_values",
    "fang::text_input::text_conversions_name_the_field",
    "fang::trusted_proxies::a_network_matches_exactly_its_leading_bits",
    "fang::trusted_proxies::client_is_the_nearest_untrusted_hop",
    "fang::trusted_proxies::every_short_field_list_follows_the_walk",
    "fang::trusted_proxies::invalid_networks_are_rejected",
    "fang::trusted_proxies::networks_match_whole_prefixes",
    "fang::websocket::close_payloads",
    "fang::websocket::decoder_does_not_reserve_unreceived_payload",
    "fang::websocket::decoder_parks_partial_headers_and_payloads",
    "fang::websocket::decoder_rejects_invalid_utf8_before_frame_or_message_ends",
    "fang::websocket::fragmented_message_errors_and_bound",
    "fang::websocket::fragmented_utf8_and_control_frames",
    "fang::websocket::handshake_requires_single_key_version_and_explicit_origin",
    "fang::websocket::masked_hello_and_partial_header",
    "fang::websocket::minimally_encoded_lengths",
    "fang::websocket::parked_output_is_bounded_and_releases_capacity",
    "fang::websocket::readiness_session_processes_buffered_and_partial_frames",
    "fang::websocket::rejects_reserved_unmasked_and_nonminimal_frames",
    "fang::websocket::rfc_accept_key",
    "fang::websocket::utf8_state_rejects_non_scalar_and_incomplete_sequences",
    "fang::worker_policy::grows_only_under_observed_pressure_and_within_bounds",
    "fang::worker_policy::rejects_bad_limits_and_inconsistent_snapshots",
    "fang::worker_policy::retires_only_resting_workers_after_continuous_quiet",
    "fang::write_deadline_is_an_independent_total_budget",
)


def require_native_inventory(run):
    text = run.stdout
    flags = re.MULTILINE | re.IGNORECASE
    if (run.returncode or re.search(ERROR_LINE, text, flags)
            or re.search(FOOTER, text, flags)
            or re.search(CRASH_LINE, text, flags)
            or re.search(r"\bcompiler panicked\b", text, flags)):
        raise AssertionError("native compiler/test process failed or emitted an unrelated diagnostic")
    starts = list(re.finditer(r"^==================== Test output for //:protocol_test:$", text, re.MULTILINE))
    ends = list(re.finditer(r"^={80}$", text, re.MULTILINE))
    if len(starts) != 1 or len(ends) != 1 or ends[0].start() <= starts[0].end():
        raise AssertionError("missing or repeated exact native test output block")
    block = text[starts[0].end():ends[0].start()].splitlines()
    if not block or block[0] != "":
        raise AssertionError("malformed native output block boundary")
    block = block[1:]
    summary = str(len(NATIVE_NAMES)) + " passed, 0 failed"
    if not block or block[-1] != summary:
        raise AssertionError("incomplete or nonterminal native test summary")
    observed = []
    for line in block[:-1]:
        name = re.fullmatch(r"ok[ \t]+(fang::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*)", line)
        if name is None:
            raise AssertionError("unrecognized native test line")
        observed.append(name.group(1))
    # A self-consistent count is insufficient: each exact expected root
    # test must run once, and no unrelated test may stand in for one.
    if len(NATIVE_NAMES) != len(set(NATIVE_NAMES)) or sorted(observed) != list(NATIVE_NAMES):
        raise AssertionError("wrong complete exact native test inventory")
    summary_lines = list(re.finditer(LINE_PREFIX + r"\d+[ \t]+passed,[ \t]+\d+[ \t]+failed[^\n]*$",
                                    text, flags))
    statuses = list(re.finditer(LINE_PREFIX + r"(?:ok|failed|ignored|skipped)\b[^\n]*$",
                               text, flags))
    if (len(summary_lines) != 1 or summary_lines[0].group() != summary
            or not starts[0].end() < summary_lines[0].start() < ends[0].start()
            or len(statuses) != len(NATIVE_NAMES)
            or any(not starts[0].end() < item.start() < ends[0].start() for item in statuses)):
        raise AssertionError("native result or summary escaped exact test block")
    passed = list(re.finditer(r"^//:protocol_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", text, re.MULTILINE))
    executed = list(re.finditer(r"^Executed 1 out of 1 test: 1 test passes\.$", text, re.MULTILINE))
    build_ok = list(re.finditer(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$", text, re.MULTILINE))
    if len(passed) != 1 or len(executed) != 1 or len(build_ok) != 1:
        raise AssertionError("missing/repeated exact uncached Bazel test success")
    # Actual #518 native job 159901949792 (05:02:45 and 05:18:49 UTC)
    # prints Build completed first; pristine (04:58:14 UTC) prints it
    # last. Bazel combines two output streams. Admit exactly those two
    # terminal sequences, not arbitrary trailing or interleaved INFO.
    size_warning = ("There were tests whose specified size is too big. Use the "
                    "--test_verbose_timeout_warnings command line option to see which ones these are.")
    process_summary = re.compile(
        r"INFO: [1-9][0-9]* processes?: "
        r"[0-9]+ (?:action cache hit|disk cache hit|internal|processwrapper-sandbox|linux-sandbox|local)"
        r"(?:, [0-9]+ (?:action cache hit|disk cache hit|internal|processwrapper-sandbox|linux-sandbox|local))*\.")
    markers = sorted((passed[0], executed[0], build_ok[0]), key=lambda item: item.start())
    if not ends[0].end() < markers[0].start():
        raise AssertionError("native success markers precede completion of test block")
    tail = [line for line in text[markers[0].start():].splitlines() if line.strip()]
    p, e, b = passed[0].group(), executed[0].group(), build_ok[0].group()
    # Only the actual standard size warning is permitted, at most once.
    # In the build-last order the standard process summary may follow it.
    if text.count(size_warning) != tail.count(size_warning) or tail.count(size_warning) > 1:
        raise AssertionError("misplaced/repeated Bazel size warning")
    if len(tail) >= 3 and tail[:2] == [p, e] and tail[-1] == b:
        middle = tail[2:-1]
        if middle and middle[0] == size_warning:
            middle = middle[1:]
        valid = not middle or (len(middle) == 1 and process_summary.fullmatch(middle[0]))
    else:
        valid = tail == [b, p, e] or tail == [b, p, e, size_warning]
    if not valid:
        raise AssertionError("unexpected/nonterminal exact uncached Bazel test success")
    return len(observed)


def native_log_controls(run, actual=True):
    # Corrupt copies of each successful actual native run. The separate
    # synthetic shape canaries call this explicitly with actual=False;
    # neither substitutes for the actual native positive.
    original = run.stdout
    names = list(re.finditer(r"^ok[ \t]+fang::[^\n]+$", original, re.MULTILINE))
    if len(names) != len(NATIVE_NAMES):
        raise AssertionError("wrong actual native controls inventory")
    name, second_name = names[:2]
    summary = re.search(r"^" + str(len(NATIVE_NAMES)) + r" passed, 0 failed$", original, re.MULTILINE)
    terminal = re.search(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$", original, re.MULTILINE)
    passed = re.search(r"^//:protocol_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", original, re.MULTILINE)
    executed = re.search(r"^Executed 1 out of 1 test: 1 test passes\.$", original, re.MULTILINE)
    if None in (name, summary, terminal, passed, executed):
        raise AssertionError("missing actual native log canary loci")
    def drop(line):
        end = line.end()
        if original[end:end + 1] == "\n":
            end += 1
        return original[:line.start()] + original[end:]
    def before_summary(line):
        return original[:summary.start()] + line + "\n" + original[summary.start():]
    def before_terminal(line):
        return original[:terminal.start()] + line + "\n" + original[terminal.start():]
    # Each candidate log retains its actual terminal ordering, including
    # the standard size warning and process summary where actually present.
    def before_first_marker(line):
        start = min(passed.start(), executed.start(), terminal.start())
        return original[:start] + line + "\n" + original[start:]
    variants = [
        (drop(name).replace(summary.group(), str(len(NATIVE_NAMES) - 1) + " passed, 0 failed", 1), 0),
        (drop(name), 0),
        (original.replace(name.group(), "ok      fang::pool::completion::unexpected_test", 1), 0),
        (original.replace(name.group(), second_name.group(), 1), 0),
        (before_summary(name.group()).replace(summary.group(), str(len(NATIVE_NAMES) + 1) + " passed, 0 failed", 1), 0),
        (before_summary("[8 / 9] error: unrelated native diagnostic"), 0),
        (before_terminal("[8 / 9] error: unrelated native diagnostic"), 0),
        (before_terminal("[8 / 9] found 2 errors"), 0),
        (before_terminal("[8 / 9] 1 passed, 0 failed"), 0),
        (before_terminal("[8 / 9] ok      fang::pool::completion::unexpected_test"), 0),
        (drop(summary), 0),
        (before_summary(summary.group()), 0),
        (original.replace(summary.group(), str(len(NATIVE_NAMES) - 1) + " passed, 1 failed", 1), 0),
        (drop(passed), 0),
        (drop(executed), 0),
        (drop(terminal), 0),
        (before_terminal(terminal.group()), 0),
        (original + "\nINFO: trailing output", 0),
        (original + "\nThere were tests whose specified size is too big. Unknown warning.", 0),
        (original + "\nINFO: 1 process: 1 internal.", 0),
        (original + "\nThere were tests whose specified size is too big. Use the "
         "--test_verbose_timeout_warnings command line option to see which ones these are.\n"
         "There were tests whose specified size is too big. Use the "
         "--test_verbose_timeout_warnings command line option to see which ones these are.", 0),
        (original[:executed.start()] + "INFO: unrelated interleaved output\n" + original[executed.start():], 0),
        (before_first_marker("INFO: fatal: unrelated native failure"), 0),
        (before_first_marker("INFO: error: unrelated native failure"), 0),
        (before_first_marker("[8 / 9] INFO: FATAL: unrelated native failure"), 0),
        (before_first_marker("ok      unrelated::other_test"), 0),
        (before_first_marker("[8 / 9] ignored unrelated::other_test"), 0),
        (before_terminal("[8 / 9] FATAL: unrelated native failure"), 0),
        (before_terminal("thread 'main' panicked at synthetic control"), 0),
        (before_terminal("[8 / 9] thread 'main' panicked at synthetic control"), 0),
        (original, 1),
    ]
    for text, code in variants:
        if text == original and code == 0:
            raise AssertionError("non-mutating native log control")
        try:
            require_native_inventory(subprocess.CompletedProcess(run.args, code, text))
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt native success evidence")
    scope = "actual" if actual else "synthetic shape"
    print(f"Refused {len(variants)} corrupt copies of the {scope} native success log", flush=True)
    require_native_inventory(run)
    return len(variants)



def native_inventory_controls():
    # Finite shape controls only. Both real pinned Bazel terminal orders
    # were independently observed; actual uncached runs get separate
    # full log corruption tests below, not these synthetic positives.
    marker = "==================== Test output for //:protocol_test:"
    summary = f"{len(NATIVE_NAMES)} passed, 0 failed"
    size = ("There were tests whose specified size is too big. Use the "
            "--test_verbose_timeout_warnings command line option to see which ones these are.")
    build = "INFO: Build completed successfully, 4 total actions"
    passed = "//:protocol_test    PASSED in 1.0s"
    executed = "Executed 1 out of 1 test: 1 test passes."
    names = ["ok      " + name for name in NATIVE_NAMES]
    for footer in ([build, passed, executed, size], [passed, executed, size, "INFO: 4 processes: 2 internal, 2 disk cache hit.", build]):
        clean = "\n".join([marker, *names, summary, "=" * 80, *footer]) + "\n"
        run = subprocess.CompletedProcess([], 0, clean)
        if require_native_inventory(run) != len(NATIVE_NAMES):
            raise AssertionError("native shape control failed")
        if native_log_controls(run, actual=False) != 31:
            raise AssertionError("wrong exact native corruption control count")
        reordered = "\n".join([marker, *reversed(names), summary, "=" * 80, *footer]) + "\n"
        require_native_inventory(subprocess.CompletedProcess([], 0, reordered))
    print("Both observed native terminal shapes and each exact corruption control accepted/refused as intended", flush=True)


def actual_test_roster(directory, native_text, verdict, options):
    # The test wrapper consumes Fang's actual NAME.tests.test-list.
    # Query the real dependency closure of that exact wrapper for the
    # configured RattleTestList producer, independently of the already
    # checked plain-harness theorem/verdict graph. Do not infer the
    # roster from its file name or merely count a successful test target.
    query = subprocess.run(
        ["bazel","aquery",*options,"--output=jsonproto","--include_commandline=true",
         "--include_artifacts=true","--include_param_files=true",
         'mnemonic("RattleTestList", deps(//:protocol_test))'],
        cwd=directory,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=1200)
    if query.returncode != 0:
        raise AssertionError("actual configured native test-list graph query failed")
    value=json.loads(query.stdout)
    fragments=indexed(value["pathFragments"])
    artifacts=indexed(value["artifacts"])
    targets=indexed(value["targets"])

    def fragment(identifier):
        pieces,seen=[],set()
        while identifier:
            if identifier in seen or identifier not in fragments:
                raise AssertionError("invalid configured native test-list path")
            seen.add(identifier)
            item=fragments[identifier]
            label=item["label"]
            if not isinstance(label,str) or not label or any(part in ("",".","..") for part in label.split("/")):
                raise AssertionError("invalid configured native test-list component")
            pieces.append(label)
            identifier=int(item.get("parentId",0))
        return "/".join(reversed(pieces))

    def path(number):
        return fragment(int(artifacts[int(number)]["pathFragmentId"]))

    configured=Path(verdict["output"]).parent
    if len(configured.parts)!=3 or configured.parts[0]!="bazel-out" or configured.parts[-1]!="bin":
        raise AssertionError("wrong configured native test-list directory")
    list_name=str(configured/"fang.tests.test-list")
    matches=[]
    for action in value["actions"]:
        for output in action.get("outputIds",[]):
            if path(output)==list_name:
                matches.append((int(output),action))
    if len(matches)!=1:
        raise AssertionError("missing or duplicate configured Fang native test-list producer")
    number,action=matches[0]
    argv=expand_args(action)
    def selected(flag):
        positions=[i for i,word in enumerate(argv) if word==flag]
        if len(positions)!=1 or positions[0]+1>=len(argv):
            raise AssertionError("missing or duplicate actual native test-list selector")
        return argv[positions[0]+1]
    if (targets[int(action["targetId"])]["label"]!="//:fang.tests"
            or action["mnemonic"]!="RattleTestList" or [int(x) for x in action["outputIds"]]!=[number]
            or len(argv)<3 or not re.fullmatch(re.escape(str(configured))+r"/external/rattle[^/]*/rattle",argv[0])
            or argv[1]!="test-list" or selected("--crate-name")!="fang" or selected("--output")!=list_name
            or argv.count("--tests")!=1 or argv[-1]!="src/lib.rt"
            or any(word in ("--fallback","--axiom","--if-io-tests","--only","--trial") for word in argv)):
        raise AssertionError("wrong actual configured Fang native test-list role")
    actual=directory/list_name
    alias=directory/"bazel-bin"/"fang.tests.test-list"
    if (not actual.is_file() or actual.is_symlink() or not alias.is_file() or alias.is_symlink()
            or not actual.samefile(alias) or actual.parent.resolve(strict=True)!=(directory/"bazel-bin").resolve(strict=True)):
        raise AssertionError("detached materialized native test-list output")
    raw=actual.read_bytes()
    if not raw or len(raw)>1024*1024:
        raise AssertionError("invalid actual native test-list size")
    names={}
    ids=set()
    for line in raw.decode("utf-8",errors="strict").splitlines():
        # Pinned run_tests.sh reads id, name, optional expected outcome
        # and expected panic text. This native gate requires every
        # listed test to be executed and reported ok, not ignored.
        words=line.split()
        if (len(words)<2 or len(words)>4 or not re.fullmatch(r"[0-9a-fA-F]+",words[0])
                or words[0] in ids or not re.fullmatch(r"fang::[A-Za-z0-9_:]+",words[1])
                or words[1] in names or (len(words)>=3 and words[2]!="panics")
                or (len(words)==4 and re.fullmatch(r"[0-9a-fA-F]+",words[3]) is None)):
            raise AssertionError("malformed, ignored or duplicate actual native test-list entry")
        ids.add(words[0])
        names[words[1]]=words[0]
    body_start=list(re.finditer(r"^=+ Test output for //:protocol_test:$",native_text,re.MULTILINE))
    body_end=list(re.finditer(r"^=+$",native_text,re.MULTILINE))
    if len(body_start)!=1 or len(body_end)!=1 or body_start[0].end()>=body_end[0].start():
        raise AssertionError("missing or duplicate complete native test envelope")
    lines=native_text[body_start[0].end():body_end[0].start()].splitlines()
    if not lines or lines[0]!="" or len(lines)<3 or lines[-1]!=f"{len(names)} passed, 0 failed":
        raise AssertionError("wrong actual test-list native count")
    ran=[]
    for line in lines[1:-1]:
        match=re.fullmatch(r"ok[ \t]+(fang::[A-Za-z0-9_:]+)",line)
        if match is None:
            raise AssertionError("unexpected actual native test result")
        ran.append(match[1])
    if (not names or len(ran)!=len(set(ran)) or set(ran)!=set(names)
            or set(names)!=set(NATIVE_NAMES)):
        raise AssertionError("actual native results do not match configured Fang test-list")
    inventory=(json.dumps(sorted(names),sort_keys=True,indent=2,ensure_ascii=True)+"\n").encode()
    return {"output":list_name,"output_id":number,"owner":"//:fang.tests","mnemonic":"RattleTestList",
            "raw_graph_sha256":hashlib.sha256(query.stdout).hexdigest(),
            "list_sha256":hashlib.sha256(raw).hexdigest(),"test_count":len(names),
            "inventory_sha256":hashlib.sha256(inventory).hexdigest()}


def test(directory, evidence=None):
    options = [
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        NATIVE_DOWNLOAD,
    ]

    # Request the actual plain harness, not a fake copy or a declared
    # source-file label for the rule's dynamically created verdict.
    publication = subprocess.run(
        ["bazel", "build", *options, "//:protocol_test_harness"],
        cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=1200,
    )
    print(publication.stdout, flush=True)
    if publication.returncode != 0:
        return publication

    completed = subprocess.run(
        ["bazel", "test", *options, "--nocache_test_results",
         "--test_output=all", "//:protocol_test"],
        cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    if completed.returncode == 0:
        print(f"Verified the exact {require_native_inventory(completed)} native protocol cases", flush=True)
        native_log_controls(completed)
        # Bind this snapshot's real configured artifacts, not just its
        # convenience aliases; no prior snapshot's graph or raw cache
        # metadata is trusted as proof of this publication.
        graph = subprocess.run(
            ["bazel", "aquery", *options, "--output=jsonproto",
             "--include_commandline=true", "--include_artifacts=true",
             "--include_param_files=true",
             "deps(//:fang + //:protocol_test_harness)"],
            cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=1200,
        )
        if graph.returncode != 0:
            raise AssertionError("positive native publication graph query failed")
        print("Positive snapshot raw action graph SHA256: "
              + hashlib.sha256(graph.stdout).hexdigest(), flush=True)
        records = check_graph_data(json.loads(graph.stdout))
        verdict, = (record for record in records if record["step"] == "verdict")
        publication_bytes = require_published_bytes(directory, verdict)
        ledger = directory / "bazel-bin" / "protocol_test_harness.verdict.axioms"
        if ledger.is_symlink() or (ledger.exists() and (not ledger.is_file() or ledger.stat().st_size != 0)):
            raise AssertionError("unexpected actual native proof axiom ledger")
        if evidence is not None:
            roster=actual_test_roster(directory,completed.stdout,verdict,options)
            evidence.update({
                "native_exit": completed.returncode,
                "native_decoded_log_sha256": hashlib.sha256(completed.stdout.encode("utf-8")).hexdigest(),
                "raw_graph_sha256": hashlib.sha256(graph.stdout).hexdigest(),
                "publication": publication_bytes,
                "explicit_no_fallback": verdict["explicit_no_fallback"],
                "explicit_axioms": verdict["explicit_axioms"],
                "declared_axiom_ledger": verdict["declared_axiom_ledger"],
                "native_roster": roster,
            })
    return completed


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def require_rejection(run, name):
    diagnostic = (
        r"^error: `pool-identity-" + re.escape(name) + r"`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/pool/identity\.rt:([1-9]\d*):([1-9]\d*)$"
    )
    text = run.stdout
    errors = list(re.finditer(r"^error: .*", text, re.MULTILINE))
    matches = list(re.finditer(diagnostic, text, re.MULTILINE))
    if (run.returncode != 1 or not matches
            or [item.start() for item in matches] != [item.start() for item in errors]):
        raise AssertionError(f"no targeted production proof rejection for {name}")

    # The exact pinned Bazel/compiler output has two failing RattleTheorem
    # actions, each followed by its own diagnostic block and counted footer,
    # then one terminal build failure. Neither undelimited compiler output
    # nor a crash/other action can stand in for the genuine same-target error.
    action_errors = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    recognized = {item.start() for item in [*errors, *action_errors]}
    if (any(item.start() not in recognized for item in
            re.finditer(r"^[ \t]*error:", text, re.MULTILINE | re.IGNORECASE))
            or re.search(r"^[ \t]*(?:fatal(?:\s+error\b|:)|panic(?:ked)?\b|internal (?:compiler )?error\b"
                         r"|segmentation fault\b|killed\b|traceback \(most recent call last\):"
                         r"|thread .+ panicked at\b|exception in thread\b)",
                         text, re.MULTILINE | re.IGNORECASE)):
        raise AssertionError(f"unrelated compiler or fatal error for {name}")

    terminal = "ERROR: Build did NOT complete successfully"
    terminals = [item for item in action_errors if item.group() == terminal]
    if (len(terminals) != 1 or not action_errors or action_errors[-1] is not terminals[0]
            or text[terminals[0].end():].strip()):
        raise AssertionError(f"missing, repeated or nonfinal terminal build summary for {name}")

    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$"
    )
    footer_pattern = r"^found\b.*\berrors?$"
    owners = {}
    attributed = []
    attributed_footers = []
    for index, error in enumerate(action_errors[:-1]):
        owner = owner_pattern.fullmatch(error.group())
        if not owner:
            raise AssertionError(f"unrelated theorem/action rejection for {name}")
        tag = owner.group(1)
        if tag in owners:
            raise AssertionError(f"repeated theorem/action owner for {name}")
        segment = text[error.end():action_errors[index + 1].start()]
        found = list(re.finditer(diagnostic, segment, re.MULTILINE))
        footers = list(re.finditer(footer_pattern, segment, re.MULTILINE))
        if not found or len({item.groups() for item in found}) != len(found):
            raise AssertionError(f"missing or repeated exact owner diagnostic for {name}: {tag}")
        expected_footer = f"found {len(found)} " + ("error" if len(found) == 1 else "errors")
        if (len(footers) != 1 or footers[0].group() != expected_footer
                or footers[0].start() < found[-1].end()):
            raise AssertionError(f"missing, miscounted or misplaced diagnostic footer for {name}: {tag}")
        owners[tag] = len(found)
        attributed.extend(error.end() + item.start() for item in found)
        attributed_footers.append(error.end() + footers[0].start())

    if set(owners) != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")
    if (attributed != [item.start() for item in matches] or sum(owners.values()) != len(matches)
            or attributed_footers != [item.start() for item in
                                     re.finditer(footer_pattern, text, re.MULTILINE)]):
        raise AssertionError(f"compiler diagnostics or footers escaped recognized action attribution for {name}")
    return dict(sorted(owners.items()))


def diagnostic_controls():
    # Finite checker controls only. They never substitute for the actual
    # mutated compiler actions. Accept both owner orderings and independently
    # counted diagnostic blocks, not a global count or a build failure alone.
    method = "advance"
    error = ("error: `pool-identity-advance` has goals that its tactic doesn't prove\n"
             "  --> src/pool/identity.rt:10:1\n")
    other_locus = error.replace(":10:1", ":11:1")
    summary = "ERROR: Build did NOT complete successfully\n"

    def action(owner, body=error, footer="found 1 error\n"):
        return (f"ERROR: /tmp/fixture/BUILD.bazel:3:15: Checking the theorem of {owner} failed: "
                f"(Exit 1): rattle failed: error executing RattleTheorem command "
                f"(from _library rule target {owner}) fixture-executable\n" + body + footer)

    production = action("//:fang")
    tested = action("//:fang.tests")
    valid = production + tested + summary
    alternate = tested + production + summary
    counted = action("//:fang", error + other_locus, "found 2 errors\n") + tested + summary

    def completed(log, code=1):
        return subprocess.CompletedProcess(args=[], returncode=code, stdout=log)

    for good in (valid, alternate, counted):
        require_rejection(completed(good), method)
    bad = (
        ("wrong exit", valid, 0, "targeted production proof"),
        ("wrong source", valid.replace("src/pool/identity.rt", "src/unrelated.rt", 1), 1,
         "targeted production proof"),
        ("outside action", error + valid, 1, "escaped recognized"),
        ("unattributed footer", "found 1 error\n" + valid, 1, "escaped recognized"),
        ("after terminal", valid + error, 1, "terminal build summary"),
        ("action after terminal", production + summary + tested, 1, "terminal build summary"),
        ("missing terminal", production + tested, 1, "terminal build summary"),
        ("duplicate terminal", valid + summary, 1, "terminal build summary"),
        ("nonblank after terminal", valid + "INFO: unrelated trailing output\n", 1, "terminal build summary"),
        ("missing test owner", production + summary, 1, "both production and test"),
        ("missing production owner", tested + summary, 1, "both production and test"),
        ("duplicate owner", production + production + tested + summary, 1, "repeated theorem/action owner"),
        ("unrelated action", action("//:unrelated") + valid, 1, "unrelated theorem/action"),
        ("unrelated compiler diagnostic", valid.replace(error, "error: unexpected compiler diagnostic\n"
                                                         "  --> src/pool/identity.rt:10:1\n", 1),
         1, "targeted production proof"),
        ("unrelated capitalized diagnostic", "Error: unexpected compiler failure\n" + valid, 1,
         "unrelated compiler or fatal"),
        ("fatal inside action", production + "fatal: compiler crashed\n" + tested + summary,
         1, "unrelated compiler or fatal"),
        ("missing footer", action("//:fang", footer="") + tested + summary, 1, "diagnostic footer"),
        ("wrong footer", action("//:fang", footer="found 2 errors\n") + tested + summary, 1,
         "diagnostic footer"),
        ("duplicate footer", action("//:fang", footer="found 1 error\nfound 1 error\n") + tested + summary,
         1, "diagnostic footer"),
        ("diagnostic after footer", production + other_locus + tested + summary, 1, "diagnostic footer"),
        ("repeated diagnostic location", action("//:fang", error + error, "found 2 errors\n") + tested + summary,
         1, "repeated exact owner diagnostic"),
    )
    for label, log, code, reason in bad:
        try:
            require_rejection(completed(log, code), method)
        except AssertionError as rejected:
            if reason not in str(rejected):
                raise AssertionError("diagnostic fixture rejected for the wrong reason: " + label) from rejected
        else:
            raise AssertionError("diagnostic fixture accepted: " + label)
    require_rejection(completed(valid), method)
    print(f"{len(bad)} exact diagnostic-attribution defects refused; clean, reordered, counted and restored "
          "fixtures accepted (no compiler action run)", flush=True)

def indexed(items):
    result = {}
    for item in items:
        identifier = int(item["id"])
        if identifier in result:
            raise AssertionError("duplicate graph identifier")
        result[identifier] = item
    return result


def expand_args(action):
    params = {}
    for item in action.get("paramFiles", []):
        name = item["execPath"]
        if name in params:
            raise AssertionError("duplicate action parameter file")
        params[name] = item["arguments"]

    def expand(arguments, active):
        for arg in arguments:
            if arg.startswith("@"):
                name = arg[1:]
                if name not in params or name in active:
                    raise AssertionError("unresolved or cyclic action parameter file")
                yield from expand(params[name], active | {name})
            else:
                yield arg
    return list(expand(action["arguments"], set()))


# All claims use the same configured root, not merely a basename in an
# arbitrary dependency. The plain harness consumes the linked test theorem;
# Fang's ordinary typing separately consumes its shared production theorem.
CLAIMS = {
    "fang.theorem": ("//:fang", "RattleTheorem", "theorem", "fang", False),
    "fang.tests.theorem": ("//:fang.tests", "RattleTheorem", "theorem", "fang", True),
    "fang.tests.linked-theorem": ("//:fang.tests", "RattleTheorem", "theorem", "fang", True),
    "fang.typing": ("//:fang", "RattleTyping", "typing", "fang", False),
    "protocol_test_harness.theorem": ("//:protocol_test_harness", "RattleTheorem",
                                     "theorem", "protocol_test_harness", False),
    "protocol_test_harness.verdict": ("//:protocol_test_harness", "RattleVerdict",
                                     "verdict", "protocol_test_harness", False),
    "fang.tests.contracts": ("//:fang.tests", "RattleContracts", "contracts", "fang", True),
    "fang.contracts": ("//:fang", "RattleContracts", "contracts", "fang", False),
}

# The pinned prove_crate declares these three side files on the contracts
# action. Only a crate's own linked/shared theorem takes its .records and
# .below in addition to the contracts; a direct dependent takes .below
# but never those records. Layouts flow to transitive shared typing of
# dependents, not to these scalar theorem or native verdict commands.
CONTRACTS = ("fang.contracts", "fang.tests.contracts")
CONTRACT_SIDES = (".below", ".records", ".layouts")
STD_CONTRACTS = {"core", "access", "alloc", "global", "heap", "os", "std"}
CONTRACT_SPEC_PATHS = ("specs/Lib.antt", "specs/Budget.antt", "specs/Chunks.antt", "specs/ContextSlots.antt",
                       "specs/Cors.antt", "specs/Edges.antt", "specs/Framing.antt", "specs/HeadLines.antt",
                       "specs/Html.antt", "specs/InputErrors.antt", "specs/JsonStrings.antt", "specs/LineBytes.antt",
                       "specs/Mime.antt", "specs/RecordErrors.antt", "specs/TextInput.antt",
                       "specs/TrustedProxies.antt", "specs/Whitespace.antt")
LOCAL_PROOF_PATHS = ("proofs/Lib.antt", "proofs/Budget.antt", "proofs/ChunkBodies.antt", "proofs/ChunkRuns.antt",
                     "proofs/Chunks.antt", "proofs/ContextSlots.antt", "proofs/Cors.antt", "proofs/Edges.antt",
                     "proofs/Framing.antt", "proofs/HeadLines.antt", "proofs/Html.antt", "proofs/InputErrors.antt",
                     "proofs/Invariants.antt", "proofs/JsonStrings.antt", "proofs/LineBytes.antt", "proofs/Mime.antt",
                     "proofs/TextInput.antt", "proofs/TrustedProxies.antt", "proofs/Whitespace.antt")
FANG_SOURCE_PATHS = ("src/lib.rt", "src/pool.rt", "src/readiness.rt", str(BOUNDS),
                     "src/protocol.rt", "src/protocol/head_lines.rt",
                     "src/protocol/edges.rt", "src/protocol/line_bytes.rt",
                     "src/pool/extra_budget.rt", "src/pool/extra_budget/extra_policy.rt",
                     "src/pool/extra_tests.rt", "src/pool/completion.rt",
                     "src/pool/ready.rt", "src/pool/ready/binary.rt",
                     "src/pool/ready/binary/preflight_tests.rt", "src/protocol/binary_headers.rt",
                     "src/protocol/header_tests.rt", "src/protocol/multipart.rt",
                     "src/protocol/multipart/stream.rt", "src/protocol/multipart/stream_tests.rt",
                     "src/protocol/ranges.rt", "src/stream.rt", "src/stream_tests.rt",
                     "src/sse.rt", "src/sse/tests.rt",
                     "src/routing.rt", "src/cors.rt", "src/server.rt",
                     "src/html.rt", "src/html/escaping.rt", "src/mime.rt", "src/mime/lookup.rt",
                     "src/protocol/whitespace.rt", "src/trusted_proxies.rt", "src/trusted_proxies/policy.rt")


def local_antt_sources(name):
    """The pinned root's own named source selections, not its dependencies."""
    _, _, step, crate, _ = CLAIMS[name]
    if step == "contracts":
        return {"--antt": CONTRACT_SPEC_PATHS, "--spec": ()}
    if step == "theorem" and crate == "fang":
        return {"--antt": LOCAL_PROOF_PATHS,
                "--spec": CONTRACT_SPEC_PATHS if name == "fang.tests.theorem" else ()}
    return {"--antt": (), "--spec": ()}


LOCAL_READS = {
    "fang.theorem": ("fang.contracts", (".below", ".records")),
    "fang.tests.linked-theorem": ("fang.tests.contracts", (".below", ".records")),
    "protocol_test_harness.theorem": ("fang.tests.contracts", (".below",)),
}


LOGIC_ROOTS = (
    ("std", "antt/lib/src"),
    ("native", "antt/lib/native/src"),
    ("collections", "antt/port/collections/src"),
    ("seplogic", "antt/port/seplogic/src"),
    ("RattleIntegers", "logic/semantics/integers/src"),
    ("RattleTrees", "logic/semantics/trees/src"),
    ("RattleIeee", "logic/semantics/ieee/src"),
    ("RattleLanguage", "logic/semantics/language/src"),
    ("RattleTypeCheck", "logic/guarantees/typecheck/src"),
    ("RattleMemory", "logic/semantics/memory/src"),
    ("RattleDenotation", "logic/semantics/denotation/src"),
    ("RattleMachine", "logic/semantics/machine/src"),
    ("RattleGuarantees", "logic/guarantees/src"),
    ("RattleLinuxInputs", "logic/linux/inputs/src"),
    ("RattleAssembly", "logic/assembly/src"),
    ("RattleRoutines", "logic/routines/src"),
    ("RattleCallTable", None),
    ("RattleLinux", "logic/linux/calls/src"),
    ("RattleAssertions", "logic/assertions/src"),
    ("RattleTriples", "logic/triples/src"),
    ("RattleOwnership", "logic/ownership/src"),
    ("RattleSpecs", "logic/specs/src"),
    ("RattleLinuxSignatures", "logic/linux/signatures/src"),
    ("RattleDescriptions", "logic/descriptions/src"),
    ("RattleGenerated", "logic/generated/src"),
    ("RattleSep", "logic/sep/src"),
    ("RattleTypes", "logic/types/src"),
    ("RattleContracts", "logic/contracts/src"),
    ("RattleStatements", "logic/statements/src"),
    ("RattleCoroutines", "logic/coroutines/src"),
    ("RattleTyping", "logic/typing/src"),
    ("RattleFutures", "logic/futures/src"),
    ("RattleGlue", "logic/glue/src"),
    ("reals", "antt/lib/reals/src"),
    ("RattleFloats", "logic/floats/src"),
    ("RattleForeign", "logic/foreign/src"),
    ("RattleSwapping", "logic/swapping/src"),
    ("text", "antt/lib/native-text/src"),
    ("RattleChecker", "logic/checker/src"),
    ("RattleLinuxDescriptors", "logic/linux/descriptors/src"),
    ("RattleReordering", "logic/reordering/src"),
    ("RattleLinuxHost", "logic/linux/host/src"),
)


# Exact source-path inventories from the immutable Rattle 3237c1496
# source trees (41 rehashed upstream Git directory trees), with the
# 27-source call-table root derived from the exact pinned model.lock
# and call_table.bzl's deterministic Lib.antt generation.
PINNED_LOGIC_SOURCES = {
  "std": [
    "Algebra.antt",
    "Algebra/Int.antt",
    "Algebra/Ring.antt",
    "Binary.antt",
    "Bool.antt",
    "Bool/Negation.antt",
    "Circle.antt",
    "Circle/LoopSpace.antt",
    "Circle/Winding.antt",
    "Equiv.antt",
    "Fin.antt",
    "Former.antt",
    "HLevel.antt",
    "HLevel/Hierarchy.antt",
    "HProp.antt",
    "HubSpoke.antt",
    "Identity.antt",
    "Int.antt",
    "Lib.antt",
    "List.antt",
    "List/Base.antt",
    "List/Basic.antt",
    "List/Defs.antt",
    "List/Defs/Forall2.antt",
    "List/Defs/IsChain.antt",
    "List/Defs/IsChainCore.antt",
    "List/Defs/IsChainMore.antt",
    "List/Defs/Lex.antt",
    "List/Defs/LexD.antt",
    "List/Defs/MemD.antt",
    "List/Defs/Nodup.antt",
    "List/Defs/Pairwise.antt",
    "List/Defs/Perm.antt",
    "List/Defs/PermD.antt",
    "List/Defs/Sublist.antt",
    "List/Defs/SublistD.antt",
    "List/Defs/Subperm.antt",
    "List/Defs/SubpermCore.antt",
    "List/Defs/SubpermMore.antt",
    "List/Lemmas.antt",
    "List/Membership.antt",
    "List/More.antt",
    "List/Permutation.antt",
    "Logic.antt",
    "Logic/Dec.antt",
    "Logic/Iff.antt",
    "Logic/Or.antt",
    "M.antt",
    "M/Indexed.antt",
    "M/Indexed/Chain.antt",
    "M/Indexed/Final.antt",
    "M/Indexed/Lambek.antt",
    "Mu.antt",
    "Nat.antt",
    "Nat/Compare.antt",
    "Nat/Fin.antt",
    "Nat/Identity.antt",
    "Option.antt",
    "Ordering.antt",
    "Path.antt",
    "Quot.antt",
    "Quot/Defs.antt",
    "Quot/Defs/Quotient.antt",
    "Quot/Defs/Setoid.antt",
    "Quot/FinMap.antt",
    "Quot/Int.antt",
    "Quot/Lemmas.antt",
    "SetTrunc.antt",
    "Sip.antt",
    "Sip/Binary.antt",
    "Sorted.antt",
    "Sum.antt",
    "Torus.antt",
    "Univalence.antt",
    "W.antt",
    "WellFounded.antt",
    "WellFounded/Base.antt",
    "WellFounded/Defs.antt",
    "WellFounded/Defs/Acc.antt",
    "WellFounded/Defs/InvImage.antt",
    "WellFounded/Defs/Nat.antt",
    "WellFounded/Defs/Subrelation.antt",
    "WellFounded/Defs/WellFounded.antt",
    "WellFounded/PSigma.antt",
    "WellFounded/Prod.antt"
  ],
  "native": [
    "Bits.antt",
    "Bool.antt",
    "Bridge.antt",
    "Compare.antt",
    "Decide.antt",
    "DivMod.antt",
    "Examples.antt",
    "Fin.antt",
    "Gcd.antt",
    "Int.antt",
    "Int/Bridge.antt",
    "Int/Defs.antt",
    "Int/Div.antt",
    "Int/Examples.antt",
    "Int/Order.antt",
    "Int/Parts.antt",
    "Int/Ring.antt",
    "Int/Universal.antt",
    "Laws.antt",
    "Lib.antt",
    "List.antt",
    "Nat.antt",
    "Numerals.antt",
    "OmegaExamples.antt",
    "Rat.antt",
    "Rat/Dec.antt",
    "Rat/Defs.antt",
    "Rat/Examples.antt",
    "Rat/FieldLaws.antt",
    "Rat/Floor.antt",
    "Rat/Frac.antt",
    "Rat/LowestTerms.antt",
    "Rat/Num.antt",
    "Rat/Order.antt",
    "Rat/Universal.antt",
    "Str.antt"
  ],
  "collections": [
    "AddMonoid.antt",
    "Bool.antt",
    "BooleanAlgebra.antt",
    "BoundedOrder.antt",
    "Category.antt",
    "Disjoint.antt",
    "Embedding.antt",
    "Equiv.antt",
    "Finset.antt",
    "Finsupp.antt",
    "Finsupp/Nat.antt",
    "Fintype.antt",
    "Function.antt",
    "Lattice.antt",
    "Lib.antt",
    "List.antt",
    "Logic.antt",
    "Multiset.antt",
    "Nat.antt",
    "Nat/Find.antt",
    "Part.antt",
    "PartialOrder.antt",
    "Quot.antt",
    "Set.antt"
  ],
  "seplogic": [
    "Bi.antt",
    "Bi/Alloc.antt",
    "Bi/Assign.antt",
    "Bi/Assign/Defs.antt",
    "Bi/Assign/Defs/Assigns.antt",
    "Bi/BUpd.antt",
    "Bi/BUpd/AtPcs.antt",
    "Bi/BUpd/AtUra.antt",
    "Bi/Basic.antt",
    "Bi/Basic/AtOp.antt",
    "Bi/Basic/AtPcs.antt",
    "Bi/Basic/Defs.antt",
    "Bi/Basic/Defs/Entailment.antt",
    "Bi/Basic/Defs/Entails.antt",
    "Bi/BigOp.antt",
    "Bi/Class.antt",
    "Bi/Class/Base.antt",
    "Bi/Class/Bi.antt",
    "Bi/Class/Laws.antt",
    "Bi/Class/OverBase.antt",
    "Bi/ClassNotation.antt",
    "Bi/Classes.antt",
    "Bi/Connectives.antt",
    "Bi/Connectives/AtOp.antt",
    "Bi/Connectives/AtPcs.antt",
    "Bi/Connectives/AtUra.antt",
    "Bi/Derived.antt",
    "Bi/Derived/Defs.antt",
    "Bi/Derived/Defs/BiBase.antt",
    "Bi/DerivedLaws.antt",
    "Bi/DerivedLaws/Defs.antt",
    "Bi/DerivedLaws/Defs/BiEntails.antt",
    "Bi/DerivedLaws/Entails.antt",
    "Bi/DerivedLaws2.antt",
    "Bi/DerivedLaws3.antt",
    "Bi/FUpd.antt",
    "Bi/Instance.antt",
    "Bi/Instance/Defs.antt",
    "Bi/Instance/Defs/SepProp.antt",
    "Bi/Instance/Defs/SepPropCore.antt",
    "Bi/Instance/Defs/SepPropMore.antt",
    "Bi/Instance/Lemmas.antt",
    "Bi/Lift.antt",
    "Bi/Lift/Base.antt",
    "Bi/Lift/Defs.antt",
    "Bi/Lift/Defs/IsFactor.antt",
    "Bi/Lift/Defs/Retract.antt",
    "Bi/Lift/Defs/SepProp.antt",
    "Bi/Lift/Defs/StorableL.antt",
    "Bi/Lift/Lemmas.antt",
    "Bi/Lift/Storable.antt",
    "Bi/Model.antt",
    "Bi/Notation.antt",
    "Bi/OwnFold.antt",
    "Bi/Persistently.antt",
    "Bi/Persistently/AtRa.antt",
    "Bi/Persistently/AtUra.antt",
    "Bi/Region.antt",
    "Bi/SProp.antt",
    "Bi/SProp/SepProp.antt",
    "Bi/Sat.antt",
    "Bi/Smoke.antt",
    "Bi/Wsat.antt",
    "Consistency.antt",
    "Consistency/Smoke.antt",
    "Lib.antt",
    "ProofMode.antt",
    "ProofMode/BigOp.antt",
    "ProofMode/Classes.antt",
    "ProofMode/ClassesMake.antt",
    "ProofMode/Expr.antt",
    "ProofMode/Instances.antt",
    "ProofMode/InstancesFrame.antt",
    "ProofMode/InstancesMake.antt",
    "ProofMode/InstancesOwn.antt",
    "ProofMode/InstancesOwn/IsOp.antt",
    "ProofMode/InstancesUpdates.antt",
    "ProofMode/Invariants.antt",
    "ProofMode/Modalities.antt",
    "ProofMode/Modalities/Defs.antt",
    "ProofMode/Modalities/Defs/ModalityAction.antt",
    "ProofMode/ModalityInstances.antt",
    "ProofMode/Region.antt",
    "ProofMode/Smoke.antt",
    "ProofMode/Tactics.antt",
    "ProofMode/Tactics/Apply.antt",
    "ProofMode/Tactics/Assumption.antt",
    "ProofMode/Tactics/Cases.antt",
    "ProofMode/Tactics/Clear.antt",
    "ProofMode/Tactics/Combine.antt",
    "ProofMode/Tactics/ExFalso.antt",
    "ProofMode/Tactics/Exists.antt",
    "ProofMode/Tactics/Frame.antt",
    "ProofMode/Tactics/Have.antt",
    "ProofMode/Tactics/HaveCore.antt",
    "ProofMode/Tactics/Induction.antt",
    "ProofMode/Tactics/Intro.antt",
    "ProofMode/Tactics/LeftRight.antt",
    "ProofMode/Tactics/Mod.antt",
    "ProofMode/Tactics/ModIntro.antt",
    "ProofMode/Tactics/Pure.antt",
    "ProofMode/Tactics/Revert.antt",
    "ProofMode/Tactics/Specialize.antt",
    "ProofMode/Tactics/Split.antt",
    "Ra.antt",
    "Ra/Auth.antt",
    "Ra/Auth/Defs.antt",
    "Ra/Auth/Defs/excl_at.antt",
    "Ra/Basic.antt",
    "Ra/Category.antt",
    "Ra/Category/Defs.antt",
    "Ra/Category/Defs/RaHom.antt",
    "Ra/Category/Defs/UraHom.antt",
    "Ra/Category/PEmpty.antt",
    "Ra/Category/PUnit.antt",
    "Ra/Category/RaCat.antt",
    "Ra/Category/UraCat.antt",
    "Ra/Cocone.antt",
    "Ra/Cocone/Base.antt",
    "Ra/Cocone/Defs.antt",
    "Ra/Cocone/Defs/CompatibleCocone.antt",
    "Ra/Cocone/Defs/ISum.antt",
    "Ra/Cocone/Defs/ISumCore.antt",
    "Ra/Cocone/Defs/ISumMore.antt",
    "Ra/Constructions.antt",
    "Ra/Constructions/Defs.antt",
    "Ra/Constructions/Defs/Emb.antt",
    "Ra/Constructions/Defs/UEmb.antt",
    "Ra/Constructions/Opt.antt",
    "Ra/Constructions/Prod.antt",
    "Ra/Constructions/Sum.antt",
    "Ra/Equiv.antt",
    "Ra/Equiv/UEmb.antt",
    "Ra/IProd.antt",
    "Ra/IndexedSum.antt",
    "Ra/IndexedSum/Base.antt",
    "Ra/IndexedSum/Defs.antt",
    "Ra/IndexedSum/Defs/ISum.antt",
    "Ra/IndexedSum/Defs/ISumCore.antt",
    "Ra/IndexedSum/Defs/ISumMore.antt",
    "Ra/IndexedSum/ISumOpt.antt",
    "Ra/IndexedSum/Lemmas.antt",
    "Ra/Instances.antt",
    "Ra/Instances/AsViewRa.antt",
    "Ra/Instances/Defs.antt",
    "Ra/Instances/Defs/Ag.antt",
    "Ra/Instances/Excl.antt",
    "Ra/Instances/FinsuppNat.antt",
    "Ra/Instances/NatAdd.antt",
    "Ra/Instances/OneShot.antt",
    "Ra/Pcs.antt",
    "Ra/Pcs/Idem.antt",
    "Ra/Region.antt",
    "Ra/Region/Defs.antt",
    "Ra/Region/Defs/Carrier.antt",
    "Ra/Region/Defs/KeyMap.antt",
    "Ra/Region/Defs/Wb.antt",
    "Ra/Share.antt",
    "Ra/Share/Defs.antt",
    "Ra/Share/Defs/PosShare.antt",
    "Ra/Smoke.antt",
    "Ra/TreeShare.antt",
    "Ra/TreeShare/Base.antt",
    "Ra/TreeShare/Defs.antt",
    "Ra/TreeShare/Defs/BinTree.antt",
    "Ra/TreeShare/Defs/PosShare.antt",
    "Ra/TreeShare/Lemmas.antt",
    "Ra/Ura.antt",
    "Sem.antt",
    "Sem/AdequateSem.antt",
    "Sem/CallStack.antt",
    "Sem/CallStack/Defs.antt",
    "Sem/CallStack/Defs/Cfg.antt",
    "Sem/CallStack/Defs/Stack.antt",
    "Sem/FUpd.antt",
    "Sem/Labels.antt",
    "Sem/Prog.antt",
    "Sem/Prog/Hoare.antt",
    "Sem/ProofMode.antt",
    "Sem/SmokeFUpd.antt",
    "Sem/Wpt.antt",
    "Sem/Wpt/Defs.antt",
    "Sem/Wpt/Defs/OrdCont.antt",
    "Sem/Wpt/Frameable.antt",
    "Smoke.antt",
    "Util.antt",
    "Util/Acc.antt",
    "Util/Acc/Option.antt",
    "Util/List.antt",
    "Util/Minimal.antt",
    "Util/Namespace.antt",
    "Util/Progress.antt",
    "Util/SetAlgebra.antt",
    "Util/Smoke.antt"
  ],
  "RattleIntegers": [
    "Integer.antt",
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Integer.antt",
    "Proofs/Modulo.antt"
  ],
  "RattleTrees": [
    "Lib.antt",
    "Node.antt",
    "Proofs.antt",
    "Proofs/Tree.antt",
    "Tree.antt",
    "Tree/Encoding.antt"
  ],
  "RattleIeee": [
    "Arithmetic.antt",
    "Bits.antt",
    "Compare.antt",
    "Convert.antt",
    "Float.antt",
    "Lib.antt",
    "Round.antt"
  ],
  "RattleLanguage": [
    "Bits.antt",
    "Bytes.antt",
    "Floats.antt",
    "Layout.antt",
    "Layout/Rules.antt",
    "Layout/Scalars.antt",
    "Layout/Shapes.antt",
    "Lib.antt",
    "Limits.antt",
    "MemoryOp.antt",
    "Operators.antt",
    "Options.antt",
    "Proofs.antt",
    "Proofs/Bytes.antt",
    "Proofs/Copying.antt",
    "Proofs/Copying/Bytes.antt",
    "Proofs/Copying/Scalars.antt",
    "Proofs/Copying/Shapes.antt",
    "Proofs/Copying/Stores.antt",
    "Proofs/EveryLayout.antt",
    "Proofs/Floats.antt",
    "Proofs/Information.antt",
    "Proofs/Layout.antt",
    "Proofs/Options.antt",
    "Proofs/Sizes.antt",
    "Proofs/Usable.antt",
    "Proofs/Usable/Arrangements.antt",
    "Proofs/Usable/Cases.antt",
    "Proofs/Usable/Checks.antt",
    "Proofs/Usable/Conditions.antt",
    "Proofs/Usable/Fields.antt",
    "Proofs/Usable/Inputs.antt",
    "Proofs/Usable/Layouts.antt",
    "Proofs/Usable/Lists.antt",
    "Proofs/Usable/NoTag.antt",
    "Proofs/Usable/Numbers.antt",
    "Proofs/Usable/Plans.antt",
    "Proofs/Usable/Sound.antt",
    "Proofs/Usable/TagInFront.antt",
    "Proofs/Usable/TagInNiche.antt",
    "Proofs/Value.antt",
    "Syntax.antt",
    "Target.antt",
    "Types.antt",
    "Value.antt"
  ],
  "RattleTypeCheck": [
    "Bodies.antt",
    "Headers.antt",
    "Items.antt",
    "Kinds.antt",
    "Lib.antt",
    "OpenTerms.antt",
    "Reports.antt",
    "Rvalues.antt",
    "Scalars.antt",
    "Vectors.antt"
  ],
  "RattleMemory": [
    "Lib.antt",
    "Memory.antt",
    "Proofs.antt",
    "Proofs/Memory.antt",
    "Result.antt",
    "ThreadLocals.antt"
  ],
  "RattleDenotation": [
    "Bulk.antt",
    "Constants.antt",
    "Context.antt",
    "Coroutine.antt",
    "Denotation.antt",
    "Expressions.antt",
    "Intrinsics.antt",
    "Lib.antt",
    "Operations.antt",
    "Platform.antt",
    "Program.antt",
    "Sha256.antt",
    "Tables.antt",
    "Vectors.antt"
  ],
  "RattleMachine": [
    "Fairness.antt",
    "History.antt",
    "Lib.antt",
    "Machine.antt",
    "Proofs.antt",
    "Proofs/Fairness.antt",
    "Proofs/History.antt",
    "Proofs/Messages.antt",
    "Proofs/Progress.antt",
    "Statics.antt",
    "Thread.antt",
    "World.antt"
  ],
  "RattleGuarantees": [
    "Calls.antt",
    "Crates.antt",
    "Guarantee.antt",
    "Index.antt",
    "Lib.antt",
    "Limit.antt",
    "Proofs.antt",
    "Proofs/Endings.antt",
    "Proofs/Termination.antt",
    "Proofs/Threads.antt",
    "Typed.antt",
    "Verified.antt"
  ],
  "RattleLinuxInputs": [
    "Inputs.antt",
    "Lib.antt"
  ],
  "RattleAssembly": [
    "Body.antt",
    "Bytes.antt",
    "Calls.antt",
    "Encoding.antt",
    "Floats.antt",
    "Forms.antt",
    "Lib.antt",
    "Machine.antt",
    "Mnemonics.antt",
    "Mnemonics/Avx512.antt",
    "Mnemonics/Floats.antt",
    "Mnemonics/General.antt",
    "Mnemonics/Places.antt",
    "Mnemonics/Registers.antt",
    "Mnemonics/Vectors.antt",
    "Notation.antt",
    "Operands.antt",
    "Operations.antt",
    "Proofs.antt",
    "Proofs/Areas.antt",
    "Proofs/Bits.antt",
    "Proofs/Fields.antt",
    "Proofs/Filling.antt",
    "Proofs/Floats.antt",
    "Proofs/Lanes.antt",
    "Proofs/Masks.antt",
    "Proofs/Running.antt",
    "Scalar.antt",
    "State.antt",
    "Vector.antt",
    "Wide.antt",
    "WideNotation.antt"
  ],
  "RattleRoutines": [
    "Lib.antt",
    "Pointers.antt",
    "Tree.antt",
    "Verified.antt"
  ],
  "RattleCallTable": [
    "Abi/Commands.antt",
    "Abi/ElfNumbers.antt",
    "Abi/Errno.antt",
    "Abi/Flags.antt",
    "Abi/Lib.antt",
    "Abi/Sysno.antt",
    "Abi/Wait.antt",
    "Base/Bits.antt",
    "Base/Lib.antt",
    "Base/Prelude.antt",
    "Init.antt",
    "Init/Basic.antt",
    "Lib.antt",
    "Linux/External/Checks.antt",
    "Linux/External/Lib.antt",
    "Linux/External/Rows.antt",
    "Linux/External/Signature.antt",
    "Linux/Lib.antt",
    "Machine/Interface.antt",
    "Machine/Lib.antt",
    "Std/BitVec.antt",
    "Std/Fin.antt",
    "Std/Int.antt",
    "Std/Lib.antt",
    "Std/List.antt",
    "Std/Nat.antt",
    "Std/Option.antt"
  ],
  "RattleLinux": [
    "Attributes.antt",
    "Calls.antt",
    "Lib.antt",
    "Messages.antt",
    "Proofs.antt",
    "Row.antt",
    "Rows.antt",
    "SystemCalls.antt",
    "Translation.antt",
    "Vectored.antt"
  ],
  "RattleAssertions": [
    "Algebra.antt",
    "Assertion.antt",
    "Derived.antt",
    "Ghost.antt",
    "Lib.antt",
    "Quantifiers.antt",
    "Shares.antt",
    "Views.antt"
  ],
  "RattleTriples": [
    "Fold.antt",
    "Leading.antt",
    "Lib.antt",
    "Locations.antt",
    "Measure.antt",
    "Memory.antt",
    "Milestones.antt",
    "Obligations.antt",
    "Outside.antt",
    "Permissions.antt",
    "Rule.antt",
    "State.antt",
    "State/Blocks.antt",
    "State/Book.antt",
    "State/Bytes.antt",
    "State/Counting.antt",
    "State/Ledger.antt",
    "State/Messages.antt",
    "State/Reasons.antt",
    "State/Roll.antt",
    "State/Sleep.antt",
    "State/Trace.antt",
    "Tests.antt",
    "Triple.antt"
  ],
  "RattleOwnership": [
    "Alive.antt",
    "Atom.antt",
    "Builtin.antt",
    "Builtin/Simd.antt",
    "Ends.antt",
    "Formula.antt",
    "Formula/Algebras.antt",
    "Formula/Binders.antt",
    "Formula/Carrying.antt",
    "Formula/Forms.antt",
    "Lib.antt",
    "Lifetime.antt",
    "Marking.antt",
    "Meaning.antt",
    "Model.antt",
    "Name.antt",
    "Needs.antt",
    "Observations.antt",
    "Observations/Observing.antt",
    "Observations/Tracking.antt",
    "Place.antt",
    "Place/Alignments.antt",
    "Place/Niches.antt",
    "Place/OwnTags.antt",
    "Place/Pin.antt",
    "Proofs.antt",
    "Proofs/Lifetime.antt",
    "Proofs/Marks.antt",
    "References.antt",
    "Setting.antt",
    "Shift.antt",
    "Slice.antt",
    "Slice/Masks.antt",
    "Source.antt",
    "Stage.antt",
    "Stored.antt",
    "Stored/Marks.antt",
    "Stored/Meaning.antt",
    "Stored/SameName.antt",
    "Stored/Setting.antt",
    "Stored/World.antt",
    "Tokens.antt",
    "Values.antt",
    "Word.antt"
  ],
  "RattleSpecs": [
    "Accounts.antt",
    "Ambient.antt",
    "Bounds.antt",
    "Contract.antt",
    "Crate.antt",
    "Exports.antt",
    "Exports/OneTriple.antt",
    "Forms.antt",
    "Forms/Constants.antt",
    "Forms/Debts.antt",
    "Forms/Facts.antt",
    "Forms/Header.antt",
    "Forms/Needs.antt",
    "Forms/Picking.antt",
    "Lib.antt",
    "Loading.antt",
    "Markers.antt",
    "Marking.antt",
    "Objects.antt",
    "Owing.antt",
    "Proofs.antt",
    "Proofs/Bounds.antt",
    "Proofs/Observed.antt",
    "Proofs/ObservedAtLevels.antt",
    "Proofs/SepAssertion.antt",
    "Proofs/SepDerived.antt",
    "Proofs/SepFold.antt",
    "Proofs/SepGhost.antt",
    "Proofs/SepLeads.antt",
    "Proofs/SepMilestones.antt",
    "Proofs/SepObtaining.antt",
    "Proofs/SepOperationsLedger.antt",
    "Proofs/SepQuantifiers.antt",
    "Proofs/SepRule.antt",
    "Proofs/SepScript.antt",
    "Proofs/SepStateRoll.antt",
    "Proofs/SepTriple.antt",
    "Proofs/SepTripleStarting.antt",
    "Proofs/SepWeaken.antt",
    "Proofs/Spec.antt",
    "Proofs/TypesAlive.antt",
    "Proofs/TypesStoredWorld.antt",
    "Proofs/Updates.antt",
    "Runtime.antt",
    "Spec.antt",
    "Steps.antt",
    "SystemCalls.antt",
    "Tables.antt",
    "Termination.antt",
    "ThisTarget.antt",
    "Thread.antt",
    "Threads.antt",
    "Weakening.antt",
    "Witness.antt"
  ],
  "RattleLinuxSignatures": [
    "Commands.antt",
    "Lib.antt",
    "Shapes.antt",
    "Signatures.antt"
  ],
  "RattleDescriptions": [
    "Callable.antt",
    "Calls.antt",
    "Changing.antt",
    "Clauses.antt",
    "Crate.antt",
    "DataType.antt",
    "Derived.antt",
    "Function.antt",
    "Futures.antt",
    "Generics.antt",
    "Generics/Any.antt",
    "Generics/ByLifetimes.antt",
    "Generics/Ending.antt",
    "Generics/Family.antt",
    "Generics/GenericMethod.antt",
    "Generics/Groups.antt",
    "Generics/Hiding.antt",
    "Generics/Picked.antt",
    "Generics/Promise.antt",
    "Heads.antt",
    "Io.antt",
    "Io/Codec.antt",
    "Io/Inputs.antt",
    "Io/Known.antt",
    "Io/Launched.antt",
    "Io/Models.antt",
    "Io/Owning.antt",
    "Io/Sessions.antt",
    "Io/Started.antt",
    "Io/Tokens.antt",
    "Lib.antt",
    "Linking.antt",
    "Linking/Builtins.antt",
    "Linking/Constant.antt",
    "Linking/Crates.antt",
    "Linking/Finding.antt",
    "Linking/Goals.antt",
    "Linking/HostFacts.antt",
    "Linking/Main.antt",
    "Linking/Marking.antt",
    "Linking/Parts.antt",
    "Linking/ReadOnly.antt",
    "Linking/Refinement.antt",
    "Linking/Sorting.antt",
    "Linking/Starts.antt",
    "Locking.antt",
    "Mode.antt",
    "Pointers.antt",
    "Program.antt",
    "Proofs.antt",
    "Proofs/IoModels.antt",
    "Prototype.antt",
    "Reader.antt",
    "Rings.antt",
    "Rows.antt",
    "Spec.antt",
    "ThreadLocal.antt",
    "Tuple.antt",
    "Use.antt",
    "Variance.antt"
  ],
  "RattleGenerated": [
    "Copying.antt",
    "Granted.antt",
    "Guards.antt",
    "Instances.antt",
    "Lib.antt",
    "Linking.antt",
    "Logic.antt",
    "Logic/Claims.antt",
    "Logic/Conditions.antt",
    "Logic/Constants.antt",
    "Logic/Contents.antt",
    "Logic/Drops.antt",
    "Logic/Families.antt",
    "Logic/Lifetimes.antt",
    "Logic/Marked.antt",
    "Logic/Members.antt",
    "Logic/OneTriple.antt",
    "Logic/Opaque.antt",
    "Logic/Shown.antt",
    "Logic/Special.antt",
    "Logic/Specs.antt",
    "Logic/Stages.antt",
    "Logic/Types.antt",
    "Logic/Types/Code.antt",
    "Logic/Types/Forms.antt",
    "Logic/Types/Ghosts.antt",
    "Logic/Types/Invariants.antt",
    "Logic/Types/Kept.antt",
    "Logic/Types/Markers.antt",
    "Logic/Types/Pointers.antt",
    "Logic/Types/Rules.antt",
    "Logic/Types/Signatures.antt",
    "Logic/Types/Values.antt",
    "Marking.antt",
    "Never.antt",
    "PointerMethods.antt",
    "Prelude.antt",
    "Prelude/Acquiring.antt",
    "Prelude/Allowed.antt",
    "Prelude/CallNames.antt",
    "Prelude/Locks.antt",
    "Prelude/Raising.antt",
    "Prelude/Runs.antt",
    "Prelude/TotalIf.antt",
    "Prelude/Triples.antt",
    "Proofs.antt",
    "Proofs/FirstValues.antt",
    "Ranges.antt",
    "Rules.antt",
    "Source.antt",
    "Source/Claims.antt",
    "Source/Code.antt",
    "Source/Data.antt",
    "Source/Families.antt",
    "Source/Functions.antt",
    "Source/Futures.antt",
    "Source/GenericMethods.antt",
    "Source/Generics.antt",
    "Source/Lifetimes.antt",
    "Source/Main.antt",
    "Source/MethodRules.antt",
    "Source/Pointers.antt",
    "Source/Traits.antt",
    "Source/Types.antt",
    "StatedFacts.antt",
    "Statics.antt",
    "Statics/Cells.antt",
    "Statics/Constants.antt",
    "Statics/FirstValues.antt",
    "Statics/Integers.antt",
    "Statics/Laws.antt",
    "Statics/Shape.antt",
    "Tables.antt",
    "Terms.antt"
  ],
  "RattleSep": [
    "Adequate.antt",
    "Adequate/Books.antt",
    "Adequate/Calls.antt",
    "Adequate/Count.antt",
    "Adequate/Endless.antt",
    "Adequate/Excuses.antt",
    "Adequate/Fair.antt",
    "Adequate/Findings.antt",
    "Adequate/Limits.antt",
    "Adequate/Machine.antt",
    "Adequate/Mirror.antt",
    "Adequate/Plans.antt",
    "Adequate/Pool.antt",
    "Adequate/Runs.antt",
    "Adequate/Seats.antt",
    "Adequate/Settled.antt",
    "Adequate/Sleepers.antt",
    "Adequate/Thread.antt",
    "Adequate/Traps.antt",
    "Adequate/Watching.antt",
    "Assertion.antt",
    "Conclusion.antt",
    "Cost.antt",
    "Derived.antt",
    "Fold.antt",
    "Ghost.antt",
    "Lib.antt",
    "Measure.antt",
    "Memory.antt",
    "Milestones.antt",
    "Obtaining.antt",
    "Operations.antt",
    "Operations/Algebra.antt",
    "Operations/Allocation.antt",
    "Operations/Atomics.antt",
    "Operations/Attributes.antt",
    "Operations/Blocking.antt",
    "Operations/BufferLists.antt",
    "Operations/Fields.antt",
    "Operations/Ledger.antt",
    "Operations/Ledger/Handing.antt",
    "Operations/Ledger/Joining.antt",
    "Operations/Ledger/Settling.antt",
    "Operations/Messages.antt",
    "Operations/Plain.antt",
    "Operations/Provenance.antt",
    "Operations/Reasons.antt",
    "Operations/Reports.antt",
    "Operations/Requests.antt",
    "Operations/SeqCst.antt",
    "Operations/SystemCalls.antt",
    "Operations/ThreadLocals.antt",
    "Outside.antt",
    "Place.antt",
    "Places.antt",
    "Places/Aggregates.antt",
    "Places/Agreement.antt",
    "Places/Alignments.antt",
    "Places/Arrays.antt",
    "Places/BareTags.antt",
    "Places/Fields.antt",
    "Places/Floats.antt",
    "Places/Laws.antt",
    "Places/Layouts.antt",
    "Places/Niches.antt",
    "Places/Offsets.antt",
    "Places/OwnTags.antt",
    "Places/Padding.antt",
    "Places/Plans.antt",
    "Places/Restricted.antt",
    "Places/Runs.antt",
    "Places/Shapes.antt",
    "Places/Structs.antt",
    "Places/Typing.antt",
    "Places/Variants.antt",
    "Places/Vectors.antt",
    "Proofs.antt",
    "Proofs/Adequacy.antt",
    "Proofs/Claim.antt",
    "Proofs/Closing.antt",
    "Proofs/Elements.antt",
    "Proofs/FairRuns.antt",
    "Proofs/Floats.antt",
    "Proofs/Fold.antt",
    "Proofs/Ieee.antt",
    "Proofs/Ieee/Bits.antt",
    "Proofs/Ieee/Chain.antt",
    "Proofs/Ieee/Class.antt",
    "Proofs/Ieee/Compare.antt",
    "Proofs/Ieee/Digits.antt",
    "Proofs/Ieee/Exact.antt",
    "Proofs/Ieee/Fields.antt",
    "Proofs/Ieee/Fits.antt",
    "Proofs/Ieee/Kept.antt",
    "Proofs/Ieee/Monotone.antt",
    "Proofs/Ieee/Nan.antt",
    "Proofs/Ieee/Nearest.antt",
    "Proofs/Ieee/Numbers.antt",
    "Proofs/Ieee/Order.antt",
    "Proofs/Ieee/Results.antt",
    "Proofs/Ieee/Signs.antt",
    "Proofs/Leads.antt",
    "Proofs/MainThread.antt",
    "Proofs/Model.antt",
    "Proofs/OneStep.antt",
    "Proofs/Operators.antt",
    "Proofs/OrdinaryRuns.antt",
    "Proofs/OrdinarySteps.antt",
    "Proofs/Possible.antt",
    "Proofs/Predicates.antt",
    "Proofs/Requests.antt",
    "Proofs/Rule.antt",
    "Proofs/Runs.antt",
    "Proofs/Sleepers.antt",
    "Proofs/Solution.antt",
    "Proofs/Totality.antt",
    "Proofs/Units.antt",
    "Proofs/Waking.antt",
    "Proofs/Wanted.antt",
    "Proofs/Weaken.antt",
    "Quantifiers.antt",
    "Rule.antt",
    "Script.antt",
    "Signature.antt",
    "State.antt",
    "State/Accessing.antt",
    "State/Addresses.antt",
    "State/Ages.antt",
    "State/Allocating.antt",
    "State/Blocks.antt",
    "State/Blocks/Exposing.antt",
    "State/Book.antt",
    "State/Buffers.antt",
    "State/Bytes.antt",
    "State/Calls.antt",
    "State/Cells.antt",
    "State/Ending.antt",
    "State/Finding.antt",
    "State/Fresh.antt",
    "State/Halves.antt",
    "State/Heap.antt",
    "State/Initial.antt",
    "State/Interpretation.antt",
    "State/Locals.antt",
    "State/Log.antt",
    "State/Messages.antt",
    "State/Model.antt",
    "State/Roll.antt",
    "State/Setbacks.antt",
    "State/Sleep.antt",
    "State/Spans.antt",
    "State/Steps.antt",
    "State/Threads.antt",
    "State/Trace.antt",
    "State/Values.antt",
    "State/Wait.antt",
    "State/Word.antt",
    "Statements.antt",
    "Statements/Accesses.antt",
    "Statements/Aligned.antt",
    "Statements/Constants.antt",
    "Statements/Control.antt",
    "Statements/Conversions.antt",
    "Statements/Copies.antt",
    "Statements/Effects.antt",
    "Statements/Expressions.antt",
    "Statements/Features.antt",
    "Statements/Floats.antt",
    "Statements/Known.antt",
    "Statements/LaneAccesses.antt",
    "Statements/Lanes.antt",
    "Statements/Loops.antt",
    "Statements/Offsets.antt",
    "Statements/Operands.antt",
    "Statements/Pointers.antt",
    "Statements/Restricted.antt",
    "Statements/Rules.antt",
    "Statements/Scalars.antt",
    "Statements/Scopes.antt",
    "Statements/Steps.antt",
    "Statements/Switches.antt",
    "Statements/Symbolic.antt",
    "Statements/Unaligned.antt",
    "Statements/Vectors.antt",
    "Statements/Waiting.antt",
    "Statements/Wide.antt",
    "Triple.antt",
    "Triple/Closed.antt",
    "Triple/Predicates.antt",
    "Typing.antt"
  ],
  "RattleTypes": [
    "Alive.antt",
    "Binders.antt",
    "Builtin.antt",
    "Builtin/Chars.antt",
    "Builtin/Elastic.antt",
    "Builtin/Floats.antt",
    "Builtin/Frozen.antt",
    "Builtin/Mutable.antt",
    "Builtin/Nested.antt",
    "Builtin/Niches.antt",
    "Builtin/Owned.antt",
    "Builtin/Pinned.antt",
    "Builtin/PointerSize.antt",
    "Builtin/Pointers.antt",
    "Builtin/Restricted.antt",
    "Builtin/Shared.antt",
    "Builtin/SharedPinMut.antt",
    "Builtin/SharedPins.antt",
    "Builtin/Simd.antt",
    "Carrying.antt",
    "Carrying/Unchanged.antt",
    "FloatSource.antt",
    "Forms.antt",
    "Formula.antt",
    "Lib.antt",
    "Lifetime.antt",
    "Marking.antt",
    "Marks.antt",
    "Model.antt",
    "Name.antt",
    "Observations.antt",
    "Observing.antt",
    "Pin.antt",
    "Rules.antt",
    "Rules/Algebras.antt",
    "Rules/Borrows.antt",
    "Rules/Held.antt",
    "Rules/Inclusion.antt",
    "Rules/Invariants.antt",
    "Rules/Large.antt",
    "Rules/Loans.antt",
    "Rules/Ownership.antt",
    "Rules/Returns.antt",
    "Rules/Threadless.antt",
    "Rules/Words.antt",
    "SameName.antt",
    "Setting.antt",
    "Slice.antt",
    "Slice/Arrays.antt",
    "Slice/Buffers.antt",
    "Slice/Elements.antt",
    "Slice/Lengths.antt",
    "Slice/Masks.antt",
    "Slice/References.antt",
    "Stage.antt",
    "Stored.antt",
    "Stored/Borrows.antt",
    "Stored/Inclusion.antt",
    "Stored/Invariants.antt",
    "Stored/Loans.antt",
    "Stored/Returns.antt",
    "Stored/Setting.antt",
    "Stored/World.antt",
    "Tracking.antt",
    "Word.antt",
    "World.antt"
  ],
  "RattleContracts": [
    "Ambient.antt",
    "AtomicSteps.antt",
    "Bounds.antt",
    "Contract.antt",
    "Copy.antt",
    "Crate.antt",
    "Forms.antt",
    "Forms/Constants.antt",
    "Forms/Debts.antt",
    "Forms/Facts.antt",
    "Forms/Header.antt",
    "Forms/ImplTrait.antt",
    "Forms/Instead.antt",
    "Forms/IoClauses.antt",
    "Forms/PayingDrop.antt",
    "Forms/RunsMain.antt",
    "Lib.antt",
    "Limits.antt",
    "Link.antt",
    "Main.antt",
    "Markers.antt",
    "Objects.antt",
    "Opaque.antt",
    "Owing.antt",
    "Program.antt",
    "Proofs.antt",
    "Proofs/Declared.antt",
    "Proofs/Digits.antt",
    "Proofs/Dyn.antt",
    "Proofs/Exports.antt",
    "Proofs/Fields.antt",
    "Proofs/Loading.antt",
    "Proofs/Markers.antt",
    "Proofs/Marking.antt",
    "Proofs/Parts.antt",
    "Proofs/Program.antt",
    "Proofs/Restricted.antt",
    "Proofs/Slices.antt",
    "Proofs/Spec.antt",
    "Proofs/Start.antt",
    "Proofs/Updates.antt",
    "Proofs/WordOps.antt",
    "Returning.antt",
    "Safe.antt",
    "Safe/Borrows.antt",
    "Safe/Control.antt",
    "Safe/Debts.antt",
    "Safe/Indirect.antt",
    "Safe/Places.antt",
    "Safe/TypingContext.antt",
    "Spec.antt",
    "Steps.antt",
    "Theorem.antt",
    "Thread.antt",
    "Threads.antt",
    "Threads/Cells.antt",
    "Threads/Escrows.antt",
    "Threads/Finish.antt",
    "Threads/Joining.antt",
    "Threads/Keys.antt",
    "Threads/Locals.antt",
    "Threads/Spawning.antt",
    "Threads/Start.antt",
    "Threads/Statics.antt",
    "Threads/Winding.antt",
    "Weakening.antt",
    "Witness.antt"
  ],
  "RattleStatements": [
    "Any.antt",
    "Changing.antt",
    "Clauses.antt",
    "Crate.antt",
    "DataType.antt",
    "Generics.antt",
    "Generics/Ending.antt",
    "Generics/GenericMethod.antt",
    "Generics/Promise.antt",
    "Goal.antt",
    "Io.antt",
    "Io/Inputs.antt",
    "Io/Known.antt",
    "Io/Models.antt",
    "Io/Owning.antt",
    "Io/Started.antt",
    "Lib.antt",
    "Linking.antt",
    "Linking/Agreeing.antt",
    "Linking/Alone.antt",
    "Linking/Bare.antt",
    "Linking/Builtins.antt",
    "Linking/Closing.antt",
    "Linking/Crates.antt",
    "Linking/Distinct.antt",
    "Linking/Executable.antt",
    "Linking/Finding.antt",
    "Linking/Headers.antt",
    "Linking/Holdings.antt",
    "Linking/InParts.antt",
    "Linking/Indexing.antt",
    "Linking/Instances.antt",
    "Linking/Launching.antt",
    "Linking/Laws.antt",
    "Linking/Loading.antt",
    "Linking/Main.antt",
    "Linking/Marking.antt",
    "Linking/Parts.antt",
    "Linking/Placing.antt",
    "Linking/Programs.antt",
    "Linking/Sorting.antt",
    "Linking/Splitting.antt",
    "Linking/Staged.antt",
    "Linking/Staged/Locals.antt",
    "Linking/Staged/Program.antt",
    "Linking/Starting.antt",
    "Linking/Statics.antt",
    "Linking/SyncStatics.antt",
    "Linking/Tables.antt",
    "Linking/ThreadLocals.antt",
    "Linking/Variants.antt",
    "Locking.antt",
    "Mode.antt",
    "Pointers.antt",
    "Program.antt",
    "Proofs.antt",
    "Proofs/Allowances.antt",
    "Proofs/Callable.antt",
    "Proofs/Calls.antt",
    "Proofs/Carrying.antt",
    "Proofs/Changing.antt",
    "Proofs/DataType.antt",
    "Proofs/Derived.antt",
    "Proofs/Effects.antt",
    "Proofs/Ending.antt",
    "Proofs/Floors.antt",
    "Proofs/Goals.antt",
    "Proofs/Handing.antt",
    "Proofs/Histories.antt",
    "Proofs/HostFacts.antt",
    "Proofs/Inherited.antt",
    "Proofs/Locking.antt",
    "Proofs/Opening.antt",
    "Proofs/OwnCalls.antt",
    "Proofs/Owning.antt",
    "Proofs/PinFields.antt",
    "Proofs/Pointers.antt",
    "Proofs/Reader.antt",
    "Proofs/Refinement.antt",
    "Proofs/Rows.antt",
    "Proofs/Sessions.antt",
    "Proofs/Settled.antt",
    "Proofs/Spec.antt",
    "Proofs/Supposing.antt",
    "Proofs/Tags.antt",
    "Proofs/ThreadLocal.antt",
    "Proofs/Triples.antt",
    "Proofs/Variance.antt",
    "Prototype.antt",
    "ReadOnly.antt",
    "Rings.antt",
    "Rows.antt",
    "Spec.antt",
    "ThisTarget.antt",
    "Use.antt"
  ],
  "RattleCoroutines": [
    "Calling.antt",
    "Frames.antt",
    "Functions.antt",
    "Labels.antt",
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Fields.antt",
    "Proofs/Frames.antt",
    "Proofs/Resuming.antt",
    "Steps.antt",
    "Suspending.antt",
    "Types.antt"
  ],
  "RattleTyping": [
    "ByHand.antt",
    "Cells.antt",
    "Context.antt",
    "Context/Pieces.antt",
    "Context/Releasing.antt",
    "Context/Reserves.antt",
    "Cursor.antt",
    "Entry.antt",
    "Facts.antt",
    "Givens.antt",
    "Holder.antt",
    "Holders.antt",
    "Holders/Arrays.antt",
    "Holders/Data.antt",
    "Holders/Elements.antt",
    "Holders/Local.antt",
    "Holders/Mending.antt",
    "Holders/Objects.antt",
    "Holders/Pair.antt",
    "Holders/Part.antt",
    "Holders/Pinned.antt",
    "Holders/Reference.antt",
    "Holders/Shell.antt",
    "Items.antt",
    "Items/Copying.antt",
    "Items/Fields.antt",
    "Items/Markers.antt",
    "Items/Stages.antt",
    "Lengthening.antt",
    "Lib.antt",
    "Loans.antt",
    "Memory.antt",
    "Proofs.antt",
    "Proofs/Citations.antt",
    "Proofs/Constants.antt",
    "Proofs/Context.antt",
    "Proofs/FloatLanes.antt",
    "Proofs/Formats.antt",
    "Proofs/Holder.antt",
    "Proofs/Inherited.antt",
    "Proofs/Integers.antt",
    "Proofs/Lanes.antt",
    "Proofs/Loans.antt",
    "Proofs/Marked.antt",
    "Proofs/Reserves.antt",
    "Proofs/Scalars.antt",
    "Proofs/Variants.antt",
    "Proofs/Vectors.antt",
    "Proofs/Wide.antt",
    "Ranges.antt",
    "Relaxed.antt",
    "Rules.antt",
    "Rules/Accesses.antt",
    "Rules/Calls.antt",
    "Rules/Calls/Callees.antt",
    "Rules/Calls/Changes.antt",
    "Rules/Control.antt",
    "Rules/Elements.antt",
    "Rules/Elements/Indices.antt",
    "Rules/Elements/Repeats.antt",
    "Rules/Escapes.antt",
    "Rules/Goals.antt",
    "Rules/Lending.antt",
    "Rules/Lending/Guards.antt",
    "Rules/Lending/LentObjects.antt",
    "Rules/Lending/Pinned.antt",
    "Rules/Lending/Pins.antt",
    "Rules/Lifetimes.antt",
    "Rules/Locals.antt",
    "Rules/Marks.antt",
    "Rules/Moves.antt",
    "Rules/Objects.antt",
    "Rules/Openings.antt",
    "Rules/Operators.antt",
    "Rules/Operators/Chars.antt",
    "Rules/Operators/Wide.antt",
    "Rules/Places.antt",
    "Rules/Pointers.antt",
    "Rules/Sealing.antt",
    "Rules/Sequences.antt",
    "Rules/Shared.antt",
    "Rules/Slices.antt",
    "Rules/Stated.antt",
    "Rules/StatedFacts.antt",
    "Rules/Switches.antt",
    "Rules/Variables.antt",
    "Rules/VariantFacts.antt",
    "Rules/Vectors.antt",
    "Rules/Vectors/Arrays.antt",
    "Rules/Vectors/Lanes.antt",
    "Scalars.antt",
    "Shape.antt",
    "Shapes.antt",
    "Skeleton.antt",
    "Values.antt"
  ],
  "RattleFutures": [
    "Entering.antt",
    "Hidden.antt",
    "Lib.antt",
    "Marking.antt",
    "Members.antt",
    "Proofs.antt",
    "Proofs/Members.antt",
    "Proofs/Overlap.antt",
    "Proofs/Polling.antt",
    "Task.antt"
  ],
  "RattleGlue": [
    "Cells.antt",
    "FirstValues.antt",
    "Instances.antt",
    "Items.antt",
    "Lib.antt",
    "Linking.antt",
    "Logic.antt",
    "Logic/Claims.antt",
    "Logic/Conditions.antt",
    "Logic/Contents.antt",
    "Logic/Specs.antt",
    "Logic/Stages.antt",
    "Logic/Types.antt",
    "Logic/Types/Forms.antt",
    "Logic/Types/Markers.antt",
    "PointerMethods.antt",
    "Proofs.antt",
    "Proofs/Claims.antt",
    "Proofs/Granted.antt",
    "Proofs/HiddenPointers.antt",
    "Proofs/Lifetimes.antt",
    "Proofs/Narrowing.antt",
    "Proofs/PointerMethods.antt",
    "Proofs/Rules.antt",
    "Proofs/Tokens.antt",
    "Proofs/Upcasts.antt",
    "Reader.antt",
    "Rings.antt",
    "Shapes.antt"
  ],
  "reals": [
    "Analysis.antt",
    "Analysis/Atan.antt",
    "Analysis/Bisect.antt",
    "Analysis/Connected.antt",
    "Analysis/Continuous.antt",
    "Analysis/Cover.antt",
    "Analysis/Deriv.antt",
    "Analysis/DerivUnique.antt",
    "Analysis/Derivative.antt",
    "Analysis/Examples.antt",
    "Analysis/Exp.antt",
    "Analysis/InfiniteSum.antt",
    "Analysis/Integral.antt",
    "Analysis/Inverse.antt",
    "Analysis/Irrational.antt",
    "Analysis/Limits.antt",
    "Analysis/Log.antt",
    "Analysis/Nets.antt",
    "Analysis/Partial.antt",
    "Analysis/PartialReal.antt",
    "Analysis/Pi.antt",
    "Analysis/Power.antt",
    "Analysis/Root.antt",
    "Analysis/Rules.antt",
    "Analysis/Series.antt",
    "Analysis/Sqrt.antt",
    "Analysis/Subcover.antt",
    "Analysis/Taylor.antt",
    "Analysis/Trig.antt",
    "Dedekind.antt",
    "Dedekind/Add.antt",
    "Dedekind/AddRat.antt",
    "Dedekind/CutOrder.antt",
    "Dedekind/Embed.antt",
    "Dedekind/Inv.antt",
    "Dedekind/InvRat.antt",
    "Dedekind/Lattice.antt",
    "Dedekind/Lim.antt",
    "Dedekind/Mul.antt",
    "Dedekind/MulRat.antt",
    "Dedekind/Real.antt",
    "Dedekind/RealCut.antt",
    "Dedekind/RealField.antt",
    "Dedekind/SupLocated.antt",
    "Dedekind/SupResized.antt",
    "Dedekind/Tends.antt",
    "Field.antt",
    "Field/Approximation.antt",
    "Field/CompleteField.antt",
    "Field/FieldLaws.antt",
    "Field/RatField.antt",
    "Field/Sequence.antt",
    "Field/Size.antt",
    "Field/Solve.antt",
    "Field/Stable.antt",
    "Field/Strict.antt",
    "Field/Sum.antt",
    "Lib.antt",
    "Rational.antt",
    "Rational/Dec.antt",
    "Rational/Frac.antt",
    "Rational/Rat.antt",
    "Rational/RatFacts.antt",
    "Rational/RatLaws.antt",
    "Solver.antt",
    "Solver/Atoms.antt",
    "Solver/Examples.antt",
    "Solver/Linear.antt",
    "Solver/Order.antt",
    "Solver/Ordered.antt",
    "Solver/Poly.antt",
    "Solver/RatSolve.antt",
    "Solver/Ring.antt",
    "Theorems.antt"
  ],
  "RattleFloats": [
    "Cited.antt",
    "Code.antt",
    "Grid.antt",
    "Ieee.antt",
    "Lib.antt",
    "Ordered.antt",
    "Proofs.antt",
    "Proofs/Bounds.antt",
    "Proofs/Closest.antt",
    "Proofs/Compare.antt",
    "Proofs/ErrorFree.antt",
    "Proofs/Exact.antt",
    "Proofs/ExactSteps.antt",
    "Proofs/FloatOps.antt",
    "Proofs/Fractions.antt",
    "Proofs/Held.antt",
    "Proofs/Narrowing.antt",
    "Proofs/Patterns.antt",
    "Proofs/Polys.antt",
    "Proofs/Powers.antt",
    "Proofs/Real.antt",
    "Proofs/Results.antt",
    "Proofs/Root.antt",
    "Proofs/RoundRat.antt",
    "Proofs/Rounding.antt",
    "Proofs/Rounds.antt",
    "Proofs/Scaling.antt",
    "Proofs/Shapes.antt",
    "Proofs/Signed.antt",
    "Proofs/Sizes.antt",
    "Proofs/Sqrt.antt",
    "Proofs/Tracking.antt",
    "Proofs/Twice.antt",
    "Proofs/Using.antt",
    "Proofs/Weights.antt",
    "Proofs/Whole.antt",
    "Report.antt",
    "Rounds.antt",
    "Solve.antt",
    "Solve/Rat.antt",
    "Solve/Real.antt",
    "Solve/Reflect.antt",
    "Solve/Stated.antt",
    "Support.antt",
    "Support/Grid.antt",
    "Support/Integers.antt",
    "Support/Numbers.antt",
    "Support/Scale.antt",
    "Support/Sets.antt",
    "Tracked.antt",
    "Tracking.antt",
    "Value.antt"
  ],
  "RattleForeign": [
    "Lib.antt",
    "Linking.antt",
    "Linking/Program.antt",
    "Verified.antt"
  ],
  "RattleSwapping": [
    "Arguments.antt",
    "Bytes.antt",
    "Entries.antt",
    "Flatness.antt",
    "Forwarding.antt",
    "Layouts.antt",
    "Lib.antt",
    "Linking.antt",
    "Pieces.antt",
    "Places.antt",
    "Reading.antt",
    "Row.antt",
    "Running.antt",
    "Scalars.antt",
    "Shapes.antt",
    "Structs.antt",
    "Stub.antt",
    "Views.antt"
  ],
  "text": [
    "Lib.antt",
    "Text.antt",
    "TextBridge.antt",
    "TextBytes.antt",
    "TextEquality.antt",
    "TextExamples.antt",
    "TextFind.antt",
    "TextLaws.antt",
    "TextLemmas.antt",
    "TextPositions.antt",
    "TextStr.antt"
  ],
  "RattleChecker": [
    "Async.antt",
    "Async/Captures.antt",
    "Async/Citations.antt",
    "Async/Frames.antt",
    "Async/Framing.antt",
    "Async/Function.antt",
    "Async/Hidden.antt",
    "Async/Locking.antt",
    "Async/Lowering.antt",
    "Async/Pins.antt",
    "Async/Recursion.antt",
    "Async/Resuming.antt",
    "Async/Rules.antt",
    "Async/Sending.antt",
    "Async/States.antt",
    "Async/Steps.antt",
    "Checking.antt",
    "Contracts.antt",
    "Function.antt",
    "Function/Bodies.antt",
    "Function/Io.antt",
    "Function/Locking.antt",
    "Generics.antt",
    "Generics/ByLifetimes.antt",
    "Generics/Cycles.antt",
    "Generics/Erasing.antt",
    "Generics/Evidence.antt",
    "Generics/Families.antt",
    "Generics/Generic.antt",
    "Generics/GenericImpls.antt",
    "Generics/GenericRules.antt",
    "Generics/HigherRanked.antt",
    "Generics/Implied.antt",
    "Generics/Inherited.antt",
    "Generics/Meets.antt",
    "Generics/Openings.antt",
    "Generics/Plain.antt",
    "Generics/PlainOpened.antt",
    "Generics/Provisos.antt",
    "Generics/RankedObjects.antt",
    "Generics/Related.antt",
    "Generics/Stored.antt",
    "Generics/Tags.antt",
    "Generics/Unpromised.antt",
    "Goals.antt",
    "Goals/Accounts.antt",
    "Goals/Assuming.antt",
    "Goals/Checks.antt",
    "Goals/Constants.antt",
    "Goals/Counters.antt",
    "Goals/EachItem.antt",
    "Goals/ItemsLeft.antt",
    "Goals/Patterns.antt",
    "Goals/Splits.antt",
    "Goals/Widening.antt",
    "Hands.antt",
    "Invariant.antt",
    "Lib.antt",
    "Lowering.antt",
    "Meaning.antt",
    "Meaning/Keys.antt",
    "Meaning/Objects.antt",
    "Meaning/Pointers.antt",
    "Operators.antt",
    "Places.antt",
    "Places/Outlines.antt",
    "Places/Pinned.antt",
    "Proofs.antt",
    "Proofs/Access.antt",
    "Proofs/Async.antt",
    "Proofs/Async/Captures.antt",
    "Proofs/Async/Creating.antt",
    "Proofs/Async/Earning.antt",
    "Proofs/Async/Frames.antt",
    "Proofs/Async/Function.antt",
    "Proofs/Async/Hidden.antt",
    "Proofs/Async/Locals.antt",
    "Proofs/Async/Locking.antt",
    "Proofs/Async/Overlap.antt",
    "Proofs/Async/Pins.antt",
    "Proofs/Async/Polls.antt",
    "Proofs/Async/Residents.antt",
    "Proofs/Async/Resting.antt",
    "Proofs/Async/Results.antt",
    "Proofs/Async/Resuming.antt",
    "Proofs/Async/Sending.antt",
    "Proofs/Async/States.antt",
    "Proofs/Async/Stops.antt",
    "Proofs/Async/Threadless.antt",
    "Proofs/Constants.antt",
    "Proofs/Constants/Conditions.antt",
    "Proofs/Constants/Holding.antt",
    "Proofs/Constants/Integers.antt",
    "Proofs/Constants/Repeating.antt",
    "Proofs/Constants/Tables.antt",
    "Proofs/Constants/Wide.antt",
    "Proofs/Contracts.antt",
    "Proofs/Contracts/NamedCalls.antt",
    "Proofs/Contracts/Starred.antt",
    "Proofs/Function.antt",
    "Proofs/Function/Exits.antt",
    "Proofs/Function/Io.antt",
    "Proofs/Function/Starting.antt",
    "Proofs/Invariant.antt",
    "Proofs/Invariant/Retyping.antt",
    "Proofs/Invariant/Slots.antt",
    "Proofs/Invariant/Snapshots.antt",
    "Proofs/Invariant/Stored.antt",
    "Proofs/Keyed.antt",
    "Proofs/Locking.antt",
    "Proofs/Locking/Accounts.antt",
    "Proofs/Locking/Changes.antt",
    "Proofs/Locking/Debts.antt",
    "Proofs/Locking/Guards.antt",
    "Proofs/Locking/Held.antt",
    "Proofs/Locking/Ledger.antt",
    "Proofs/Locking/Limits.antt",
    "Proofs/Locking/Paying.antt",
    "Proofs/Locking/Returning.antt",
    "Proofs/Locking/Swaps.antt",
    "Proofs/Objects.antt",
    "Proofs/Operators.antt",
    "Proofs/Paths.antt",
    "Proofs/Paths/Footprints.antt",
    "Proofs/Paths/Ghosts.antt",
    "Proofs/Paths/Indices.antt",
    "Proofs/Paths/Narrowing.antt",
    "Proofs/Paths/Pinned.antt",
    "Proofs/Paths/Ties.antt",
    "Proofs/Paths/Visits.antt",
    "Proofs/Paths/Words.antt",
    "Proofs/Planting.antt",
    "Proofs/Planting/Pinned.antt",
    "Proofs/Readers.antt",
    "Proofs/Regions.antt",
    "Proofs/Soundness.antt",
    "Proofs/Soundness/Blocks.antt",
    "Proofs/Soundness/Checks.antt",
    "Proofs/Soundness/Loops.antt",
    "Proofs/Soundness/Scopes.antt",
    "Proofs/Steps.antt",
    "Proofs/Steps/Addresses.antt",
    "Proofs/Steps/ByHand.antt",
    "Proofs/Steps/Calls.antt",
    "Proofs/Steps/Calls/GhostCalls.antt",
    "Proofs/Steps/Calls/GhostDrops.antt",
    "Proofs/Steps/Data.antt",
    "Proofs/Steps/Drops.antt",
    "Proofs/Steps/Dyns.antt",
    "Proofs/Steps/Dyns/Boxes.antt",
    "Proofs/Steps/Dyns/HiddenFutures.antt",
    "Proofs/Steps/Dyns/Hiding.antt",
    "Proofs/Steps/Dyns/LentDyns.antt",
    "Proofs/Steps/Dyns/Opened.antt",
    "Proofs/Steps/Dyns/Openings.antt",
    "Proofs/Steps/Dyns/Reseating.antt",
    "Proofs/Steps/Escapes.antt",
    "Proofs/Steps/Facts.antt",
    "Proofs/Steps/Flags.antt",
    "Proofs/Steps/Invariants.antt",
    "Proofs/Steps/Lifetimes.antt",
    "Proofs/Steps/Moves.antt",
    "Proofs/Steps/Pins.antt",
    "Proofs/Steps/Pins/Drops.antt",
    "Proofs/Steps/Pins/Fields.antt",
    "Proofs/Steps/Pins/Whole.antt",
    "Proofs/Steps/PrivateFields.antt",
    "Proofs/Steps/Releases.antt",
    "Proofs/Steps/Replanting.antt",
    "Proofs/Steps/Retiring.antt",
    "Proofs/Steps/Scalars.antt",
    "Proofs/Steps/Sealing.antt",
    "Proofs/Steps/Shared.antt",
    "Proofs/Steps/Slices.antt",
    "Proofs/Steps/Slices/Bounds.antt",
    "Proofs/Steps/Slices/Elements.antt",
    "Proofs/Steps/Slices/InEach.antt",
    "Proofs/Steps/Slices/Indexing.antt",
    "Proofs/Steps/Slices/Lengths.antt",
    "Proofs/Steps/Slices/Lent.antt",
    "Proofs/Steps/Slices/Simd.antt",
    "Proofs/Steps/Slices/Vectors.antt",
    "Proofs/Steps/Statics.antt",
    "Proofs/Steps/Statics/StaticCode.antt",
    "Proofs/Steps/Statics/StaticObjects.antt",
    "Proofs/Steps/Wide.antt",
    "Proofs/Steps/Writes.antt",
    "Proofs/Tags.antt",
    "Proofs/Tests.antt",
    "Proofs/Turns.antt",
    "Rules.antt",
    "Rules/ByHand.antt",
    "Rules/Cases.antt",
    "Rules/Damage.antt",
    "Rules/Dyns.antt",
    "Rules/Elementwise.antt",
    "Rules/Flags.antt",
    "Rules/Joins.antt",
    "Rules/Keyed.antt",
    "Rules/StepRules.antt",
    "Rules/Wide.antt",
    "Starred.antt",
    "Steps.antt",
    "Tables.antt",
    "Terms.antt",
    "Tests.antt"
  ],
  "RattleLinuxDescriptors": [
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Checking.antt",
    "Proofs/Seen.antt",
    "Proofs/Steps.antt",
    "Proofs/Streams.antt",
    "Proofs/Unique.antt",
    "Streams.antt",
    "Table.antt"
  ],
  "RattleReordering": [
    "Early.antt",
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Actions.antt",
    "Proofs/Basics.antt",
    "Proofs/Claims.antt",
    "Proofs/Paired.antt",
    "Proofs/Reordered.antt",
    "Proofs/Reports.antt",
    "Proofs/Retraced.antt",
    "Proofs/Trees.antt",
    "Reports.antt"
  ],
  "RattleLinuxHost": [
    "Attributes.antt",
    "Host.antt",
    "Lib.antt",
    "Lists.antt",
    "Loading.antt",
    "Messages.antt",
    "Parameters.antt",
    "Proofs.antt",
    "Queues.antt",
    "Statics.antt"
  ]
}


def logic_root_specs(repo, verdict):
    return {name: ("external/" + repo + "+call_table+call_table/src" if place is None
                   else "external/" + repo + "/" + place)
            for name, place in LOGIC_ROOTS if verdict or name != "RattleLinuxHost"}



def check_graph_data(graph):
    targets = indexed(graph["targets"])
    fragments = indexed(graph["pathFragments"])
    artifacts = indexed(graph["artifacts"])
    sets = indexed(graph["depSetOfFiles"])

    path_cache, input_cache = {}, {}

    def artifact_path(identifier):
        identifier = int(identifier)
        if identifier in path_cache:
            return path_cache[identifier]
        fragment = int(artifacts[int(identifier)]["pathFragmentId"])
        parts, seen = [], set()
        while fragment:
            if fragment in seen:
                raise AssertionError("cyclic graph path")
            seen.add(fragment)
            item = fragments[fragment]
            parts.append(item["label"])
            fragment = int(item.get("parentId", 0))
        result = "/".join(reversed(parts))
        path_cache[identifier] = result
        return result

    def input_ids(action):
        key = id(action)
        if key in input_cache:
            return input_cache[key]
        seen, pending, result = set(), list(action.get("inputDepSetIds", [])), set()
        while pending:
            identifier = int(pending.pop())
            if identifier in seen:
                continue
            seen.add(identifier)
            group = sets[identifier]
            result.update(int(value) for value in group.get("directArtifactIds", []))
            pending.extend(group.get("transitiveDepSetIds", []))
        input_cache[key] = result
        return result

    # Resolve exact producer identities including the side outputs. A
    # similarly named artifact in an unrelated configuration is not evidence.
    all_claimed = tuple(CLAIMS) + tuple(
        name + side for name in CONTRACTS for side in CONTRACT_SIDES)
    selected = {name: [] for name in all_claimed}
    path_ids = {}
    produced_by = {}
    for value in artifacts:
        path_ids.setdefault(artifact_path(value), []).append(value)
    for action in graph["actions"]:
        for raw_id in action.get("outputIds", []):
            identifier = int(raw_id)
            path = artifact_path(identifier)
            produced_by.setdefault(identifier, []).append(action)
            name = Path(path).name
            if name in selected:
                selected[name].append((action, identifier, path))
    if any(len(entries) != 1 for entries in selected.values()):
        raise AssertionError("missing or competing exact proof output")
    selected = {name: entries[0] for name, entries in selected.items()}
    for name, (_, identifier, path) in selected.items():
        if path_ids[path] != [identifier] or len(produced_by[identifier]) != 1:
            raise AssertionError("ambiguous selected artifact identity " + name)
    directory = Path(selected["protocol_test_harness.verdict"][2]).parent
    if (len(directory.parts) != 3 or directory.parts[0] != "bazel-out"
            or directory.parts[-1] != "bin" or not re.fullmatch(r"[A-Za-z0-9._+~-]+", directory.parts[1])):
        raise AssertionError("unexpected proof configuration output directory")
    if any(Path(path).name == "protocol_test_harness.verdict.axioms"
           for path in path_ids):
        raise AssertionError("unexpected declared native protocol axiom ledger")

    def required_values(argv, flag):
        if any(arg.startswith(flag + "=") for arg in argv):
            raise AssertionError("malformed proof flag " + flag)
        values = []
        for offset, arg in enumerate(argv):
            if arg == flag:
                if offset + 1 >= len(argv) or argv[offset + 1].startswith("--"):
                    raise AssertionError("missing flag value " + flag)
                values.append(argv[offset + 1])
        return values

    def flag_value(argv, flag):
        values = required_values(argv, flag)
        if len(values) != 1:
            raise AssertionError("missing or repeated proof flag " + flag)
        return values[0]

    def reject_selector(argv, flag):
        if any(arg == flag or arg.startswith(flag + "=") for arg in argv):
            raise AssertionError("unexpected proof selector " + flag)

    def exact_input(action, path, source=False):
        identifiers = path_ids.get(path, [])
        if len(identifiers) != 1:
            raise AssertionError("missing or competing artifact identity " + path)
        identifier = identifiers[0]
        if identifier not in input_ids(action) or (source and produced_by.get(identifier)):
            raise AssertionError("missing declared input or manufactured source " + path)
        return identifier


    def exact_maker(identifier, owner, mnemonic=None):
        path = artifact_path(identifier)
        makers = produced_by.get(identifier, [])
        if (path_ids.get(path) != [identifier] or len(makers) != 1
                or targets[int(makers[0]["targetId"])]["label"] != owner
                or (mnemonic is not None and makers[0]["mnemonic"] != mnemonic)):
            raise AssertionError("wrong or detached exact artifact producer " + path)
        return makers[0]

    def maker_side(action, primary, suffix):
        path = artifact_path(primary) + suffix
        identifiers = path_ids.get(path, [])
        makers = produced_by.get(identifiers[0], []) if len(identifiers) == 1 else []
        if (len(identifiers) != 1 or len(makers) != 1 or makers[0] is not action
                or identifiers[0] not in {int(value) for value in action["outputIds"]}):
            raise AssertionError("wrong or detached same-producer side artifact " + path)
        return identifiers[0]

    def require_produced_input(consumer, producer, argv):
        action, _, _ = selected[consumer]
        _, identifier, path = selected[producer]
        actual = {value for value in input_ids(action) if Path(artifact_path(value)).name == producer}
        named = [arg for arg in argv if Path(arg).name == producer]
        if actual != {identifier} or named != [path]:
            raise AssertionError("missing, competing or detached proof input " + producer)
        return path, identifier

    # The side artifact must come from the very same RattleContracts
    # action as its primary file, not just exist at a plausible path.
    for name in CONTRACTS:
        action, _, output = selected[name]
        for side in CONTRACT_SIDES:
            producer, _, path = selected[name + side]
            if producer is not action or path != output + side:
                raise AssertionError("detached own contracts side producer " + name + side)

    commands, command_inputs, producer_bindings = {}, {}, {}
    contract_output_offsets = {}
    compiler_identity, logic_identities = None, {}

    for name, (owner, mnemonic, step, crate, tests) in CLAIMS.items():
        action, _, output = selected[name]
        if (targets[int(action["targetId"])]["label"] != owner or action["mnemonic"] != mnemonic
                or output != str(directory / name)):
            raise AssertionError("wrong owner, mnemonic or relocated output " + name)
        outputs = [artifact_path(value) for value in action["outputIds"]]
        if outputs.count(output + ".cache") != 1 or any(path.endswith(".verdict.axioms") for path in outputs):
            raise AssertionError("missing proof cache output or unexpected declared axiom ledger")
        cache_id = maker_side(action, selected[name][1], ".cache")
        argv = expand_args(action)
        commands[name] = argv
        if len(argv) < 3 or argv[1] != step:
            raise AssertionError("missing or wrong proof command")
        executable = Path(argv[0])
        if (executable.name != "rattle" or executable.parent.parent != directory / "external"
                or not re.fullmatch(r"rattle(?:[+~][A-Za-z0-9._+~-]*)?", executable.parent.name)):
            raise AssertionError("unexpected pinned compiler path")
        actual_inputs = {str(executable): exact_input(action, str(executable))}
        identity = (str(executable), actual_inputs[str(executable)])
        if compiler_identity is None:
            compiler_identity = identity
        if identity != compiler_identity:
            raise AssertionError("selected actions disagree on the pinned compiler")
        compiler = identity[1]
        repo = executable.parent.name
        compiler_action = exact_maker(compiler, "@@" + repo + "//:bootstrapped", "Genrule")
        compiler_source = "external/" + repo + "/build/rattle"
        producer_bindings[name] = {
            "compiler_source_id": exact_input(compiler_action, compiler_source, source=True),
            "compiler_maker_target_id": int(compiler_action["targetId"]),
            "proof_cache_id": cache_id,
        }

        if (flag_value(argv, "--crate-name") != crate or flag_value(argv, "--output") != output
                or argv.count("--tests") != int(tests) or any(arg.startswith("--tests=") for arg in argv)):
            raise AssertionError("wrong crate, output or test theorem selection")
        # A contracts producer's own exact output is not a contracts input.
        # Record only the single value position just validated by --output.
        # All other occurrences of that spelling remain subject to input checks.
        if name in CONTRACTS:
            contract_output_offsets[name] = argv.index("--output") + 1
        # Reject proof-scope narrowing and non-executable verdict modes
        # in these eight exact local actions. The pinned standard library
        # contracts below remain external dependency evidence, not scoped
        # theorem claims; their own legitimate selections are untouched.
        for selector in ("--unproved-module", "--unproved", "--if-io-tests", "--sliced", "--axiom", "--fallback",
                         "--only", "--trial", "--no-callees", "--records", "--mir"):
            reject_selector(argv, selector)
        if step == "verdict":
            if argv.count("--no-fallback") != 1 or any(arg.startswith("--no-fallback=") for arg in argv):
                raise AssertionError("native verdict did not use explicit no-fallback")
        else:
            reject_selector(argv, "--no-fallback")
        logic = executable.parent / "bazel"
        for flag, path in (
                ("--checked-logic", logic / ("checked_linux_logic" if step == "verdict" else "checked_logic")),
                ("--logic-hashes", logic / ("linux_logic.hashes" if step == "verdict" else "logic.hashes"))):
            if flag_value(argv, flag) != str(path):
                raise AssertionError("wrong checked logic or hash input " + flag)
            actual_inputs[str(path)] = exact_input(action, str(path))
            identity = (str(path), actual_inputs[str(path)])
            key = (step == "verdict", flag)
            if logic_identities.setdefault(key, identity) != identity:
                raise AssertionError("selected actions disagree on the checked logic")

        linux = step == "verdict"
        logic_path, logic_id = logic_identities[(linux, "--checked-logic")]
        hashes_path, hashes_id = logic_identities[(linux, "--logic-hashes")]
        logic_target = "checked_linux_logic" if linux else "checked_logic"
        hashes_target = "linux_logic" if linux else "logic"
        logic_action = exact_maker(logic_id, "@@" + repo + "//bazel:" + logic_target, "RattleLogic")
        hashes_action = exact_maker(hashes_id, "@@" + repo + "//bazel:" + hashes_target, "Action")
        producer_bindings[name].update(checked_logic_maker_target_id=int(logic_action["targetId"]),
                                       logic_hash_maker_target_id=int(hashes_action["targetId"]))
        if (exact_input(logic_action, hashes_path) != hashes_id
                or exact_input(logic_action, str(executable)) != compiler):
            raise AssertionError("detached checked logic compiler or hash producer")
        if linux:
            base_logic_path, base_logic_id = logic_identities[(False, "--checked-logic")]
            if exact_input(logic_action, base_logic_path) != base_logic_id:
                raise AssertionError("detached checked Linux logic base producer")
            producer_bindings[name]["checked_linux_base_logic_id"] = base_logic_id

        if step in ("contracts", "theorem") and crate == "fang":
            if flag_value(argv, "--untracked") != "src/lib.rt":
                raise AssertionError("wrong Fang proof or contracts root source")
            for path in FANG_SOURCE_PATHS:
                actual_inputs[path] = exact_input(action, path, source=True)
        elif step == "theorem":
            root = "external/" + executable.parent.name + "/bazel/harness/plain.rt"
            if flag_value(argv, "--untracked") != root:
                raise AssertionError("wrong plain harness source")
            actual_inputs[root] = exact_input(action, root, source=True)

        # The pinned root globs all local specs and proofs. Bind exactly the
        # named files of the current root to source artifact IDs, not just
        # Lib.antt. Contracts read all the specs; the three Fang theorem
        # actions read all the proofs. Only the nonlinked test theorem
        # additionally reads the original specs, via --spec.
        expected = local_antt_sources(name)
        named_by_flag = {}
        local_ids = set()
        for flag, paths in expected.items():
            named = [Path(path).name + "=" + path for path in paths]
            supplied = required_values(argv, flag)
            if len(supplied) != len(named) or set(supplied) != set(named):
                raise AssertionError("wrong exact local AnTT source selection for " + name + " " + flag)
            named_by_flag.update((value, flag) for value in named)
            for path in paths:
                identifier = exact_input(action, path, source=True)
                actual_inputs[path] = identifier
                local_ids.add(identifier)

        def own_antt(path):
            return path.startswith(("proofs/", "specs/", "lemmas/")) and path.endswith(".antt")

        # Every own AnTT argument must carry the correct preceding selector;
        # a bare, unselected, duplicate or wrong-flag spelling is not evidence.
        seen_named = set()
        for offset, arg in enumerate(argv):
            if own_antt(arg):
                raise AssertionError("bare local AnTT source argument for " + name)
            _, separator, path = arg.partition("=")
            if separator and own_antt(path):
                flag = named_by_flag.get(arg)
                if (flag is None or offset == 0 or argv[offset - 1] != flag
                        or arg in seen_named):
                    raise AssertionError("bare, duplicate or incorrectly selected local AnTT source for " + name)
                seen_named.add(arg)
        declared_local = {identifier for identifier in input_ids(action)
                          if own_antt(artifact_path(identifier))}
        if seen_named != set(named_by_flag) or declared_local != local_ids:
            raise AssertionError("unselected or detached declared local AnTT source for " + name)
        command_inputs[name] = actual_inputs

    for consumer, producer in (("fang.typing", "fang.theorem"),
                               ("protocol_test_harness.verdict", "fang.tests.linked-theorem"),
                               ("protocol_test_harness.verdict", "protocol_test_harness.theorem")):
        path, identifier = require_produced_input(consumer, producer, commands[consumer])
        command_inputs[consumer][path] = identifier
    # Bind local contracts and their same-producer side inputs to the
    # actual shared/linked/harness consumer actions. All other selected
    # actions must not substitute a local contract. In particular the
    # nonlinked test theorem reads neither its own generated contracts
    # nor any of their side artifacts.
    for name, argv in commands.items():
        action, _, _ = selected[name]
        inputs = input_ids(action)
        expected = LOCAL_READS.get(name)
        contract_flags = required_values(argv, "--contracts")
        output_offset = contract_output_offsets.get(name)
        # The pinned crate step and shared typing name every .contracts
        # input with its own --contracts flag. Check both directions:
        # a detached value, another selector, or a declared but unselected
        # external contracts file cannot satisfy the argument/input chain.
        contract_args = [(offset, arg) for offset, arg in enumerate(argv)
                         if offset != output_offset and arg.endswith(".contracts")]
        if ([arg for _, arg in contract_args] != contract_flags
                or any(offset == 0 or argv[offset - 1] != "--contracts"
                       for offset, _ in contract_args)):
            raise AssertionError("bare or incorrectly selected contracts argument in " + name)
        if len(contract_flags) != len(set(contract_flags)):
            raise AssertionError("repeated --contracts value in " + name)
        selected_contract_ids, external_names, external_side_ids = set(), set(), set()
        external_bindings = {}
        for path in contract_flags:
            identifier = exact_input(action, path)
            selected_contract_ids.add(identifier)
            if path in (str(directory / contract) for contract in CONTRACTS):
                continue
            # The actual parent graph contains precisely the seven pinned
            # standard-library contracts, not arbitrary dependencies.
            # Bind each exact producer, its own compiler/logic arguments and
            # all side output identities. This is not a recursive proof of std.
            repo = Path(argv[0]).parent.name
            external = directory / "external" / repo / "library"
            crate = Path(path).name.removesuffix(".contracts")
            if (crate not in STD_CONTRACTS or crate in external_names
                    or path != str(external / crate / (crate + ".contracts"))):
                raise AssertionError("unexpected external contracts selection for " + name)
            external_names.add(crate)
            maker = exact_maker(identifier, "@@" + repo + "//library/" + crate + ":" + crate,
                                "RattleContracts")
            words = expand_args(maker)
            logic_path, logic_id = logic_identities[(False, "--checked-logic")]
            hashes_path, hashes_id = logic_identities[(False, "--logic-hashes")]
            if (len(words) < 3 or words[1] != "contracts" or flag_value(words, "--output") != path
                    or flag_value(words, "--crate-name") != crate
                    or exact_input(maker, words[0]) != compiler_identity[1]
                    or flag_value(words, "--checked-logic") != logic_path
                    or exact_input(maker, logic_path) != logic_id
                    or flag_value(words, "--logic-hashes") != hashes_path
                    or exact_input(maker, hashes_path) != hashes_id):
                raise AssertionError("detached external contracts command/compiler/logic for " + name)
            sides = {suffix: maker_side(maker, identifier, suffix)
                     for suffix in (*CONTRACT_SIDES, ".cache")}
            if {int(value) for value in maker["outputIds"]} != {identifier, *sides.values()}:
                raise AssertionError("unexpected external contracts outputs for " + name)
            required_side = ".layouts" if CLAIMS[name][2] == "typing" else ".below"
            side_id = sides[required_side]
            if exact_input(action, path + required_side) != side_id:
                raise AssertionError("detached external contracts side input for " + name)
            external_side_ids.add(side_id)
            external_bindings[crate] = {"contract_id": identifier, "maker_target_id": int(maker["targetId"]),
                                        "same_producer_side_ids": sides, "selected_side_id": side_id}
            command_inputs[name][path] = identifier
            command_inputs[name][path + required_side] = side_id
        producer_bindings[name]["external_contract_producers"] = external_bindings
        required_external = set() if CLAIMS[name][2] == "verdict" else STD_CONTRACTS
        if external_names != required_external:
            raise AssertionError("wrong exact pinned external contracts selection for " + name)
        actual_contract_ids = {value for value in inputs
                               if artifact_path(value).endswith(".contracts")}
        if selected_contract_ids != actual_contract_ids:
            raise AssertionError("unselected or detached declared contracts input in " + name)
        for contract in CONTRACTS:
            for side in ("", *CONTRACT_SIDES):
                artifact_name = contract + side
                _, identifier, path = selected[artifact_name]
                actual = {value for value in inputs if Path(artifact_path(value)).name == artifact_name}
                named = [arg for offset, arg in enumerate(argv)
                         if offset != output_offset and Path(arg).name == artifact_name]
                needs_local = expected is not None and expected[0] == contract
                required = needs_local and (not side or side in expected[1])
                if actual != ({identifier} if required else set()):
                    raise AssertionError("missing, competing or unexpected local proof input "
                                         + artifact_name + " for " + name)
                if named != ([path] if required and not side else []):
                    raise AssertionError("missing, repeated or detached local proof argument "
                                         + artifact_name + " for " + name)
                if contract_flags.count(path) != int(required and not side):
                    raise AssertionError("wrong local --contracts selection for " + name)
                if required:
                    command_inputs[name][path] = identifier
        local_side_ids = {selected[expected[0] + side][1] for side in expected[1]} if expected else set()
        if ({identifier for identifier in inputs if ".contracts." in Path(artifact_path(identifier)).name}
                != external_side_ids | local_side_ids
                or any(".contracts." in Path(arg).name for arg in argv)):
            raise AssertionError("unexpected private contracts side input or argument for " + name)
    # Resolve the full pinned four-stage logical hash chain, then bind
    # every selected local proof and its exact external contract makers
    # to the same named roots and declared source IDs. Only relative
    # checked paths, IDs and command digests enter the retained record.
    def validate_logic_chain():
        executable, compiler = compiler_identity
        repo = Path(executable).parent.name
        prefix = directory / "external" / repo / "bazel"
        script = "external/" + repo + "/bazel/hash_library.sh"
        roots = logic_root_specs(repo, True)
        names = tuple(roots)
        if (len(names) != 42 or names[15] != "RattleRoutines"
                or names[16] != "RattleCallTable" or names[36] != "RattleSwapping"
                or names[37] != "text" or names[40] != "RattleReordering"
                or names[41] != "RattleLinuxHost"):
            raise AssertionError("wrong pinned logical stage partition")
        stages = (("compiler_logic", names[:16], 494, 494),
                  ("stated_logic", names[16:37], 1017, 1511),
                  ("logic", names[37:41], 238, 1749),
                  ("linux_logic", names[41:], 10, 1759))
        inherited, named, predecessor = set(), [], None
        stage_records, closures = [], {}
        for role, stage_names, added_count, total_count in stages:
            path = str(prefix / (role + ".hashes"))
            ids = path_ids.get(path, [])
            if len(ids) != 1:
                raise AssertionError("missing or competing logical hash artifact " + path)
            identifier = ids[0]
            maker = exact_maker(identifier, "@@" + repo + "//bazel:" + role, "Action")
            if ({int(value) for value in maker["outputIds"]} != {identifier}
                    or identifier in input_ids(maker)):
                raise AssertionError("wrong exact logical hash producer output role " + role)
            script_id = exact_input(maker, script, source=True)
            argv = expand_args(maker)
            header = "set -e\nexec > " + path + "\n"
            # Pinned Bazel 9.3.1 ShellCommand.arguments(): unpadded
            # run_shell with no arguments is exactly bash -c command.
            # The pinned logic.bzl command fits the Linux 64k limit.
            if (len(argv) != 3 or argv[:2] != ["/bin/bash", "-c"]
                    or not argv[2].startswith(header) or len(argv[2]) > 64000):
                raise AssertionError("wrong exact logical hash action shell " + role)
            commands = argv[2][len(header):].split("\n")
            predecessors = {i for i in input_ids(maker) if artifact_path(i).endswith(".hashes")}
            if predecessor is None:
                if predecessors:
                    raise AssertionError("unexpected compiler logical hash predecessor")
            else:
                if (predecessors != {predecessor} or not commands
                        or commands[0] != "cat " + artifact_path(predecessor)):
                    raise AssertionError("detached exact logical hash predecessor " + role)
                commands = commands[1:]
            if len(commands) != len(stage_names):
                raise AssertionError("wrong exact logical hash root count " + role)
            current, by_root = set(), {}
            for command, root_name in zip(commands, stage_names):
                place = roots[root_name]
                command_prefix = "bash " + script + " " + root_name + " '" + place + "' "
                if not command.startswith(command_prefix):
                    raise AssertionError("wrong exact named logical hash root " + root_name)
                relpaths = command[len(command_prefix):].split(" ")
                if len(relpaths) != len(set(relpaths)) or set(relpaths) != set(PINNED_LOGIC_SOURCES[root_name]):
                    raise AssertionError("wrong exact pinned logical root source inventory " + root_name)
                root_ids = {exact_input(maker, place + "/" + rel, source=True) for rel in relpaths}
                if len(root_ids) != len(relpaths) or current.intersection(root_ids):
                    raise AssertionError("competing logical hash sources " + root_name)
                current.update(root_ids)
                by_root[root_name] = sorted(root_ids)
            if current != {i for i in input_ids(maker) if artifact_path(i).endswith(".antt")}:
                raise AssertionError("unselected or detached logical hash sources " + role)
            if current.intersection(inherited) or len(current) != added_count:
                raise AssertionError("wrong exact stage logical hash source count " + role)
            inherited |= current
            named += [name + "=" + roots[name] for name in stage_names]
            if len(inherited) != total_count:
                raise AssertionError("wrong cumulative logical source count " + role)
            stage_records.append({"role": role, "output_id": identifier, "target_id": int(maker["targetId"]),
                                  "script_id": script_id, "predecessor_id": predecessor,
                                  "added_source_count": added_count, "cumulative_source_count": total_count,
                                  "root_count": len(named), "source_ids_by_root": by_root,
                                  "arguments_sha256": hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest()})
            if role in ("logic", "linux_logic"):
                closures[role == "linux_logic"] = (set(inherited), list(named), identifier)
            predecessor = identifier

        checked_records = {}
        for linux, (sources, named_roots, hash_id) in closures.items():
            checked_path, checked_id = logic_identities[(linux, "--checked-logic")]
            if logic_identities[(linux, "--logic-hashes")][1] != hash_id:
                raise AssertionError("wrong final logical hash association")
            role = "checked_linux_logic" if linux else "checked_logic"
            maker = exact_maker(checked_id, "@@" + repo + "//bazel:" + role, "RattleLogic")
            if ({int(i) for i in maker["outputIds"]} != {checked_id}
                    or checked_id in input_ids(maker)):
                raise AssertionError("wrong exact checked-logic output role " + role)
            argv = expand_args(maker)
            if (flag_value(argv, "--output") != checked_path
                    or flag_value(argv, "--logic-hashes") != artifact_path(hash_id)
                    or required_values(argv, "--logic") != named_roots
                    or {i for i in input_ids(maker) if artifact_path(i).endswith(".hashes")} != {hash_id}
                    or {i for i in input_ids(maker) if artifact_path(i).endswith(".antt")} != sources):
                raise AssertionError("wrong exact checked logic roots or source inputs " + role)
            base_path, base_id = logic_identities[(False, "--checked-logic")]
            if ({i for i in input_ids(maker) if Path(artifact_path(i)).name in
                 ("checked_logic", "checked_linux_logic")} != ({base_id} if linux else set())):
                raise AssertionError("wrong exact checked logic predecessor " + role)
            # Exact pinned proofs.bzl _checked_logic_impl and
            # _prover_action, with Bazel 9.3.1 run_shell's empty $0
            # padding before the real "logic" compiler command.
            # Do not accept comments or substring imitations of exec/cp.
            exec_line = 'exec ' + executable + ' "$@"'
            expected_lines = ["set -e"]
            if linux:
                expected_lines += ["cp -RL " + base_path + "/. " + checked_path,
                                   "chmod -R u+w " + checked_path]
            expected_shell = "\n".join(expected_lines + [exec_line])
            if (len(argv) < 5 or argv[:2] != ["/bin/bash", "-c"] or argv[3] != ""
                    or compiler not in input_ids(maker)
                    or argv[2].split("\n")[-1] != exec_line):
                raise AssertionError("checked logic does not use exact compiler " + role)
            if argv[2] != expected_shell:
                if linux:
                    raise AssertionError("checked Linux logic does not copy exact checked base")
                raise AssertionError("checked logic does not use exact compiler " + role)
            expected_args = ["logic", "--crate-name", role, "--output", checked_path,
                             "--threads", "12", "--logic-hashes", artifact_path(hash_id)]
            expected_args += [word for root in named_roots for word in ("--logic", root)]
            if argv[4:] != expected_args:
                raise AssertionError("wrong exact checked logic compiler arguments " + role)
            checked_records[linux] = {"role": role, "output_id": checked_id,
                                      "target_id": int(maker["targetId"]), "hash_id": hash_id,
                                      "compiler_id": compiler, "predecessor_id": base_id if linux else None,
                                      "root_count": len(named_roots), "source_count": len(sources),
                                      "source_ids_sha256": hashlib.sha256(json.dumps(sorted(sources)).encode()).hexdigest(),
                                      "arguments_sha256": hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest()}
        return closures, stage_records, checked_records

    logic_closures, hash_stages, checked_logic_records = validate_logic_chain()
    logical_prefixes = tuple(place + "/" for place in logic_root_specs(
        Path(compiler_identity[0]).parent.name, True).values())
    def bind_logical_sources(action, argv, linux, role):
        sources, names, _ = logic_closures[linux]
        if required_values(argv, "--logic") != names:
            raise AssertionError("wrong exact named logic root selection " + role)
        if not sources <= input_ids(action):
            raise AssertionError("detached exact checked logical sources " + role)
        actual_logical_ids = {i for i in input_ids(action) if artifact_path(i).endswith(".antt")
                              and artifact_path(i).startswith(logical_prefixes)}
        if actual_logical_ids != sources:
            raise AssertionError("unexpected or extra logical source input " + role)

    # Defer the full chain checks until the prior exact per-role and side
    # checks have succeeded; preserve their diagnostic attribution.
    for name, argv in commands.items():
        linux = CLAIMS[name][2] == "verdict"
        action, _, _ = selected[name]
        bind_logical_sources(action, argv, linux, name)
        producer_bindings[name]["checked_logic_source_binding"] = checked_logic_records[linux]
    for crate in sorted(STD_CONTRACTS):
        path = str(directory / "external" / Path(compiler_identity[0]).parent.name /
                   "library" / crate / (crate + ".contracts"))
        identifier, = path_ids[path]
        maker = exact_maker(identifier, "@@" + Path(compiler_identity[0]).parent.name +
                            "//library/" + crate + ":" + crate, "RattleContracts")
        bind_logical_sources(maker, expand_args(maker), False, crate + ".contracts")

    # Retain this complete chain once, not repeated 8 times. All selected
    # records bind a checked maker by ID and digest above.
    producer_bindings["fang.theorem"]["logical_hash_stages"] = hash_stages

    # Pinned rules.bzl _binary_impl publishes the successful verdict
    # through _publish: exactly one source, a distinct executable and the
    # same configured target. Reject a copied unproved/other executable or
    # a matching path spelling detached from the actual verdict artifact.
    verdict_action, verdict_id, verdict_path = selected["protocol_test_harness.verdict"]
    published_path = str(directory / "protocol_test_harness")
    published_ids = path_ids.get(published_path, [])
    competing_publications = {identifier for identifier in produced_by
                              if Path(artifact_path(identifier)).name == "protocol_test_harness"}
    if (len(published_ids) != 1 or competing_publications != {published_ids[0]}):
        raise AssertionError("missing or competing exact native publication")
    published_id = published_ids[0]
    publisher = exact_maker(published_id, "//:protocol_test_harness", "RattlePublish")
    if (int(publisher["targetId"]) != int(verdict_action["targetId"])
            or {int(i) for i in publisher["outputIds"]} != {published_id}
            or published_id == verdict_id):
        raise AssertionError("wrong exact native publication output or configured owner")
    if input_ids(publisher) != {verdict_id}:
        raise AssertionError("native publication source is not exact proved verdict")
    publish_argv = expand_args(publisher)
    if publish_argv != ["/bin/bash", "-c", 'cp "$1" "$2"', "", verdict_path, published_path]:
        raise AssertionError("wrong exact native publication command")
    publication = {"owner": "//:protocol_test_harness", "mnemonic": "RattlePublish",
                   "target_id": int(publisher["targetId"]), "output": published_path,
                   "output_id": published_id, "verdict_input": verdict_path, "verdict_input_id": verdict_id,
                   "arguments_sha256": hashlib.sha256(json.dumps(publish_argv, separators=(",", ":")).encode()).hexdigest()}

    records = []
    for name, argv in commands.items():
        owner, mnemonic, step, crate, tests = CLAIMS[name]
        record = {"owner": owner, "mnemonic": mnemonic, "step": step, "crate": crate, "tests": tests,
                  "output": selected[name][2], "output_id": selected[name][1],
                  "argument_count": len(argv),
                  "expanded_arguments_sha256": hashlib.sha256(
                      json.dumps(argv, separators=(",", ":")).encode()).hexdigest(),
                  "actual_checked_input_paths_and_ids": command_inputs[name],
                  "verified_producer_inputs": producer_bindings[name]}
        if name in CONTRACTS:
            record["same_producer_contract_side_outputs"] = {
                selected[name + side][2]: selected[name + side][1] for side in CONTRACT_SIDES
            }
        if name in ("fang.tests.theorem", "fang.tests.linked-theorem"):
            record["consumes_own_test_contracts"] = name == "fang.tests.linked-theorem"
        if step == "verdict":
            record.update(explicit_no_fallback=True, explicit_axioms=[], declared_axiom_ledger=False,
                          exact_native_publication=publication)
        records.append(record)
        print(json.dumps(record, sort_keys=True), flush=True)
    print("Native protocol verdict: explicit no fallback, no --axiom and no declared axiom ledger", flush=True)
    return records


def require_published_bytes(directory, verdict_record=None):
    """Compare actual bytes, not just graph names or matching digests.

    The native test and its equivalent/restored builds publish the plain
    harness under bazel-bin. Bazel may symlink the parent directory, not
    the executable outputs themselves. The original graph additionally
    binds both exact configured artifact paths to the same actual files.
    """
    aliases = [directory / "bazel-bin" / "protocol_test_harness.verdict",
               directory / "bazel-bin" / "protocol_test_harness"]
    declared = None
    if verdict_record is not None:
        publication = verdict_record["exact_native_publication"]
        verdict_path, published_path = map(Path, (verdict_record["output"], publication["output"]))
        parent = verdict_path.parent
        if (len(parent.parts) != 3 or parent.parts[0] != "bazel-out" or parent.parts[2] != "bin"
                or re.fullmatch(r"[A-Za-z0-9._+~-]+", parent.parts[1]) is None
                or verdict_path.name != "protocol_test_harness.verdict"
                or published_path != parent / "protocol_test_harness"
                or publication["verdict_input"] != str(verdict_path)
                or publication["verdict_input_id"] != verdict_record["output_id"]
                or publication["output_id"] == verdict_record["output_id"]):
            raise AssertionError("wrong exact on-disk native publication association")
        declared = [directory / verdict_path, directory / published_path]
        for alias, path in zip(aliases, declared):
            if (not path.is_file() or path.is_symlink() or not alias.is_file() or alias.is_symlink()
                    or not alias.samefile(path)):
                raise AssertionError("native publication alias is not exact configured graph artifact")

    # Open files without following a symlink at the final path. Compare
    # in bounded chunks and keep only a common digest and byte count.
    def open_regular(path):
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            raise AssertionError("native publication output missing or invalid") from error
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            os.close(descriptor)
            raise AssertionError("native publication output is not regular")
        return os.fdopen(descriptor, "rb")

    def witness(handle):
        info = os.fstat(handle.fileno())
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode)

    with open_regular(aliases[0]) as verdict, open_regular(aliases[1]) as published:
        before = (witness(verdict), witness(published))
        if declared is not None:
            for path, state in zip(declared, before):
                info = path.stat()
                if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != state[:2]:
                    raise AssertionError("native publication alias changed after graph association")
        if not (before[1][4] & 0o111):
            raise AssertionError("native published output is not executable")
        digest = hashlib.sha256()
        size = 0
        while True:
            left, right = verdict.read(1024 * 1024), published.read(1024 * 1024)
            if left != right:
                raise AssertionError("native published bytes differ from proved verdict")
            if not left:
                break
            digest.update(left)
            size += len(left)
        if size == 0:
            raise AssertionError("empty native publication")
        if (before != (witness(verdict), witness(published))
                or size != before[0][2] or size != before[1][2]):
            raise AssertionError("native publication changed during exact byte comparison")
    result = {"byte_equal": True, "bytes": size, "sha256": digest.hexdigest()}
    print("Native published executable byte-matches proved verdict: "
          + json.dumps(result, sort_keys=True), flush=True)
    return result


def check_graph(path, report_path):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    print("Raw action graph SHA256: " + digest, flush=True)
    records = check_graph_data(json.loads(raw))
    verdict, = (record for record in records if record["step"] == "verdict")
    verdict["actual_native_publication_bytes"] = require_published_bytes(ROOT, verdict)
    # Retain only validated relative paths, IDs, selected flags, hashes and
    # the exact association. Never upload the raw graph, argv, action env,
    # param files, filesystem paths outside the checked relative roots or
    # arbitrary process environment values.
    head, base = os.environ["FANG_PROOF_HEAD"], os.environ.get("FANG_PROOF_BASE", "")
    pin = os.environ["RATTLE_COMMIT"]
    if (not re.fullmatch(r"[0-9a-f]{40}", head)
            or (base and not re.fullmatch(r"[0-9a-f]{40}", base))
            or pin != "3237c1496bb7566637d2bacf51c67d8c984d4e56"):
        raise AssertionError("invalid pinned graph association")
    report = {"head_sha": head, "base_sha": base or None, "rattle_commit": pin,
              "bazel_version": "9.3.1", "raw_graph_sha256": digest, "checked_actions": records}
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def graph_fixture():
    # Finite checker controls, not evidence that Bazel emitted these actions.
    # Model the selected pinned actions, with shared artifact IDs, actual
    # paths, a parameter file and a transitive input dep-set.
    directory = "bazel-out/k8-fastbuild/bin/"
    compiler = directory + "external/rattle+/rattle"
    logic = directory + "external/rattle+/bazel/"
    graph = {"targets": [], "artifacts": [], "pathFragments": [], "depSetOfFiles": [], "actions": []}
    by_path = {}

    def artifact(path):
        if path not in by_path:
            identifier = len(graph["artifacts"]) + 1
            by_path[path] = identifier
            graph["artifacts"].append({"id": identifier, "pathFragmentId": identifier})
            graph["pathFragments"].append({"id": identifier, "label": path})
        return by_path[path]

    logical_roots = logic_root_specs("rattle+", True)
    def logical_inventory(linux):
        selected = logic_root_specs("rattle+", linux)
        args = [word for name, place in selected.items() for word in ("--logic", name + "=" + place)]
        paths = [place + "/" + rel for name, place in selected.items()
                 for rel in PINNED_LOGIC_SOURCES[name]]
        return args, paths

    owner_ids = {}
    for name, (owner, mnemonic, step, crate, tests) in CLAIMS.items():
        if owner not in owner_ids:
            identifier = len(owner_ids) + 1
            owner_ids[owner] = identifier
            graph["targets"].append({"id": identifier, "label": owner})
        output = directory + name
        checked = logic + ("checked_linux_logic" if step == "verdict" else "checked_logic")
        hashes = logic + ("linux_logic.hashes" if step == "verdict" else "logic.hashes")
        args = [compiler, step, "--crate-name", crate, "--output", output,
                "--checked-logic", checked, "--logic-hashes", hashes]
        paths = [compiler, checked, hashes]
        logical_args, logical_paths = logical_inventory(step == "verdict")
        args += logical_args
        paths += logical_paths
        if tests:
            args.append("--tests")
        if step == "theorem" and crate == "fang":
            for proof in LOCAL_PROOF_PATHS:
                args += ["--antt", Path(proof).name + "=" + proof]
                paths.append(proof)
            args += ["--untracked", "src/lib.rt"]
            paths += list(FANG_SOURCE_PATHS)
            if name == "fang.tests.theorem":
                for spec in CONTRACT_SPEC_PATHS:
                    args += ["--spec", Path(spec).name + "=" + spec]
                    paths.append(spec)
        elif step == "contracts":
            args += ["--untracked", "src/lib.rt"]
            paths += list(FANG_SOURCE_PATHS)
            for spec in CONTRACT_SPEC_PATHS:
                args += ["--antt", Path(spec).name + "=" + spec]
                paths.append(spec)
        elif step == "theorem":
            root = "external/rattle+/bazel/harness/plain.rt"
            args += ["--untracked", root]
            paths.append(root)
        elif step == "typing":
            paths.append(directory + "fang.theorem")
            args.append(paths[-1])
        elif step == "verdict":
            args.append("--no-fallback")
            consumed = [directory + "fang.tests.linked-theorem", directory + "protocol_test_harness.theorem"]
            paths += consumed
            args += consumed

        if step != "verdict":
            # Model the actual parent graph's seven standard-library
            # contracts and role-specific same-producer side inputs.
            for standard in sorted(STD_CONTRACTS):
                external_contract = directory + "external/rattle+/library/" + standard + "/" + standard + ".contracts"
                args += ["--contracts", external_contract]
                paths += [external_contract, external_contract + (".layouts" if step == "typing" else ".below")]
        if name in LOCAL_READS:
            contract, sides = LOCAL_READS[name]
            path = directory + contract
            args += ["--contracts", path]
            paths += [path] + [path + side for side in sides]
        outputs = [artifact(output), artifact(output + ".cache")]
        if name in CONTRACTS:
            outputs += [artifact(output + side) for side in CONTRACT_SIDES]
        dep_id = len(graph["depSetOfFiles"]) + 1
        graph["depSetOfFiles"].append({"id": dep_id, "directArtifactIds": [artifact(path) for path in paths[1:]]})
        graph["depSetOfFiles"].append({"id": dep_id + 1, "directArtifactIds": [artifact(paths[0])],
                                      "transitiveDepSetIds": [dep_id]})
        nominal = output + ".params"
        graph["actions"].append({"targetId": owner_ids[owner], "mnemonic": mnemonic,
                                 "outputIds": outputs,
                                 "inputDepSetIds": [dep_id + 1], "arguments": [compiler, "@" + nominal],
                                 "paramFiles": [{"execPath": nominal, "arguments": args[1:]}]})
    # Append support producers after the selected actions. The existing
    # finite controls still address each selected action's two original
    # synthetic input dep-sets by its stable index.
    def support(owner, mnemonic, outputs, inputs, args):
        identifier = len(graph["targets"]) + 1
        graph["targets"].append({"id": identifier, "label": owner})
        dep_id = len(graph["depSetOfFiles"]) + 1
        graph["depSetOfFiles"].append({"id": dep_id, "directArtifactIds": [artifact(path) for path in inputs]})
        graph["actions"].append({"targetId": identifier, "mnemonic": mnemonic,
                                 "outputIds": [artifact(path) for path in outputs],
                                 "inputDepSetIds": [dep_id], "arguments": args})

    support("@@rattle+//:bootstrapped", "Genrule", [compiler], ["external/rattle+/build/rattle"], [])
    # Exact pinned source inventory for all four hash stages, followed
    # by the two checked-logic actions and their actual command shapes.
    names = tuple(logical_roots)
    script = "external/rattle+/bazel/hash_library.sh"
    predecessor = None
    for role, added in (("compiler_logic", names[:16]), ("stated_logic", names[16:37]),
                        ("logic", names[37:41]), ("linux_logic", names[41:])):
        path = logic + role + ".hashes"
        header = "set -e\nexec > " + path + "\n"
        commands = ["cat " + predecessor] if predecessor is not None else []
        inputs = [script] + ([predecessor] if predecessor is not None else [])
        for name in added:
            place = logical_roots[name]
            relpaths = PINNED_LOGIC_SOURCES[name]
            commands.append("bash " + script + " " + name + " '" + place + "' " + " ".join(relpaths))
            inputs += [place + "/" + rel for rel in relpaths]
        support("@@rattle+//bazel:" + role, "Action", [path], inputs,
                ["/bin/bash", "-c", header + "\n".join(commands)])
        predecessor = path
    for linux in (False, True):
        checked = logic + ("checked_linux_logic" if linux else "checked_logic")
        hashes = logic + ("linux_logic.hashes" if linux else "logic.hashes")
        logical_args, logical_paths = logical_inventory(linux)
        shell = "set -e\n" + (("cp -RL " + logic + "checked_logic/. " + checked + "\nchmod -R u+w " +
                  checked + "\n") if linux else "") + 'exec ' + compiler + ' "$@"'
        support("@@rattle+//bazel:" + ("checked_linux_logic" if linux else "checked_logic"),
                "RattleLogic", [checked], [compiler, hashes] + logical_paths +
                ([logic + "checked_logic"] if linux else []),
                ["/bin/bash", "-c", shell, "", "logic", "--crate-name",
                 "checked_linux_logic" if linux else "checked_logic", "--output", checked,
                 "--threads", "12", "--logic-hashes", hashes] + logical_args)
    # Keep the existing standard-support last-action fixture layout;
    # publish is a second action of the same actual native harness target.
    publish_path = directory + "protocol_test_harness"
    verdict_path = directory + "protocol_test_harness.verdict"
    dep_id = len(graph["depSetOfFiles"]) + 1
    graph["depSetOfFiles"].append({"id": dep_id, "directArtifactIds": [artifact(verdict_path)]})
    graph["actions"].append({"targetId": owner_ids["//:protocol_test_harness"], "mnemonic": "RattlePublish",
                             "outputIds": [artifact(publish_path)], "inputDepSetIds": [dep_id],
                             "arguments": ["/bin/bash", "-c", 'cp "$1" "$2"', "", verdict_path, publish_path]})
    for standard in sorted(STD_CONTRACTS):
        external_contract = directory + "external/rattle+/library/" + standard + "/" + standard + ".contracts"
        support("@@rattle+//library/" + standard + ":" + standard, "RattleContracts",
                [external_contract] + [external_contract + side for side in (*CONTRACT_SIDES, ".cache")],
                [compiler, logic + "checked_logic", logic + "logic.hashes"] + logical_inventory(False)[1],
                [compiler, "contracts", "--crate-name", standard, "--output", external_contract,
                 "--checked-logic", logic + "checked_logic", "--logic-hashes", logic + "logic.hashes"] +
                logical_inventory(False)[0])
    return graph, by_path


def check_graph_fixtures():
    import copy

    graph, paths = graph_fixture()
    records = check_graph_data(graph)
    if len(records) != len(CLAIMS):
        raise AssertionError("missing finite graph evidence")
    verdict, = (record for record in records if record["step"] == "verdict")
    publication = verdict["exact_native_publication"]
    if (publication["verdict_input_id"] != verdict["output_id"]
            or publication["output_id"] == verdict["output_id"]
            or publication["output"] != verdict["output"].removesuffix(".verdict")):
        raise AssertionError("missing finite exact publication association")
    # Both legitimate contracts producers name a unique own --output;
    # neither that argument nor its artifact is a consumed contracts input.
    for contract in CONTRACTS:
        record, = (item for item in records if Path(item["output"]).name == contract)
        if record["output"] in record["actual_checked_input_paths_and_ids"]:
            raise AssertionError("own contracts output was reported as an input")
    # Arbitrary nonselected command and environment content must not enter
    # the retained record. Only actual checked paths/IDs and command hashes
    # are kept; this is a finite output-shape control, not a proof action.
    private_fixture = copy.deepcopy(graph)
    marker = "fixture-secret-not-an-actual-secret"
    private_fixture["actions"][0]["environmentVariables"] = [{"key": "TOKEN", "value": marker}]
    private_fixture["actions"][0]["paramFiles"][0]["arguments"] += ["--env", "fang/FIXTURE=" + marker]
    serialized = json.dumps(check_graph_data(private_fixture))
    if marker in serialized or "environmentVariables" in serialized or "paramFiles" in serialized:
        raise AssertionError("unselected graph content escaped the scrubbed record")

    def refused(change, reason=None, exact=False):
        bad = copy.deepcopy(graph)
        change(bad)
        try:
            check_graph_data(bad)
        except AssertionError as rejected:
            if reason is not None and (str(rejected) != reason if exact else reason not in str(rejected)):
                raise AssertionError("proof graph fixture rejected for the wrong reason") from rejected
            return
        raise AssertionError("malformed proof graph accepted")

    def params(bad, index):
        return bad["actions"][index]["paramFiles"][0]["arguments"]

    def detach_contract_selector(bad, index, path):
        argv = params(bad, index)
        offset = argv.index(path)
        if offset == 0 or argv[offset - 1] != "--contracts":
            raise ValueError("fixture contracts selector missing")
        del argv[offset - 1]

    def remove_contract_selection(bad, index, path):
        argv = params(bad, index)
        offset = argv.index(path)
        if offset == 0 or argv[offset - 1] != "--contracts":
            raise ValueError("fixture contracts selector missing")
        del argv[offset - 1:offset + 1]

    def remove_input(bad, index, path):
        for dep in bad["depSetOfFiles"][index * 2:index * 2 + 2]:
            if paths[path] in dep["directArtifactIds"]:
                dep["directArtifactIds"].remove(paths[path])
                return
        raise ValueError("fixture input missing")

    directory = "bazel-out/k8-fastbuild/bin/"
    compiler = directory + "external/rattle+/rattle"
    logic = directory + "external/rattle+/bazel/"
    for index, (_, _, step, _, tests) in enumerate(CLAIMS.values()):
        # Exercise both bare and assignment spellings independently for
        # every exact scoped action, including the native verdict.
        for flag in ("--unproved-module", "--unproved", "--if-io-tests", "--sliced", "--axiom", "--fallback",
                     "--only", "--trial", "--no-callees", "--records", "--mir"):
            reason = "unexpected proof selector " + flag
            refused(lambda bad, i=index, f=flag: params(bad, i).extend([f]), reason)
            refused(lambda bad, i=index, f=flag: params(bad, i).append(f + "=bad"), reason)
        for path in (compiler, logic + ("checked_linux_logic" if step == "verdict" else "checked_logic"),
                     logic + ("linux_logic.hashes" if step == "verdict" else "logic.hashes")):
            refused(lambda bad, i=index, p=path: remove_input(bad, i, p))
        for flag in ("--crate-name", "--output", "--checked-logic", "--logic-hashes"):
            refused(lambda bad, i=index, f=flag: params(bad, i).__setitem__(
                params(bad, i).index(f) + 1, "wrong/detached"))
        refused(lambda bad, i=index: bad["actions"][i]["outputIds"].pop())
        refused(lambda bad, i=index: bad["actions"][i]["outputIds"].remove(
            paths[directory + tuple(CLAIMS)[i] + ".cache"]))
        if tests:
            refused(lambda bad, i=index: params(bad, i).remove("--tests"))
        else:
            refused(lambda bad, i=index: params(bad, i).append("--tests"))
    for index in (0, 1, 2, 6, 7):
        for path in FANG_SOURCE_PATHS:
            refused(lambda bad, i=index, p=path: remove_input(bad, i, p),
                    "missing declared input or manufactured source")
    for index, path in ((3, "fang.theorem"), (5, "fang.tests.linked-theorem"),
                        (5, "protocol_test_harness.theorem"), (2, "fang.tests.contracts")):
        refused(lambda bad, i=index, p=path: remove_input(bad, i, directory + p))
        refused(lambda bad, i=index, p=path: params(bad, i).remove(directory + p))
    own = directory + "fang.tests.contracts"
    refused(lambda bad: detach_contract_selector(bad, 2, own))
    refused(lambda bad: params(bad, 2).extend(["--contracts", own]))
    refused(lambda bad: params(bad, 1).extend(["--contracts", own]))
    refused(lambda bad: bad["depSetOfFiles"][2]["directArtifactIds"].append(paths[own]))
    # Each current local proof/spec file has both its real selector and
    # unique declared source ID checked. Corrupt those independently,
    # including the HeadLines and Invariants files introduced by #503.
    def detach_local_selector(bad, index, value):
        argv = params(bad, index)
        offset = argv.index(value)
        del argv[offset - 1]

    def omit_local_selection(bad, index, value):
        argv = params(bad, index)
        offset = argv.index(value)
        del argv[offset - 1:offset + 1]

    for index, name in enumerate(CLAIMS):
        selections = local_antt_sources(name)
        allowed = {path for values in selections.values() for path in values}
        for flag, selected_paths in selections.items():
            for path in selected_paths:
                named = Path(path).name + "=" + path
                refused(lambda bad, i=index, p=path: remove_input(bad, i, p),
                        "missing declared input or manufactured source")
                refused(lambda bad, i=index, v=named: omit_local_selection(bad, i, v),
                        "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: detach_local_selector(bad, i, v),
                        "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: params(bad, i).__setitem__(
                    params(bad, i).index(v), v.split("=", 1)[0] + "=detached/" + Path(v.split("=", 1)[1]).name),
                    "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: params(bad, i).__setitem__(
                    params(bad, i).index(v) - 1, "--interface"),
                    "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, f=flag, v=named: params(bad, i).extend([f, v]),
                        "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: params(bad, i).append(v),
                        "bare, duplicate or incorrectly selected local AnTT source")
                refused(lambda bad, i=index, p=path: params(bad, i).append(p),
                        "bare local AnTT source argument")
        for path in sorted(set(LOCAL_PROOF_PATHS + CONTRACT_SPEC_PATHS) - allowed):
            refused(lambda bad, i=index, p=path:
                    bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(paths[p]),
                    "unselected or detached declared local AnTT source")


    # Both own contracts producers and every same-producer side output
    # are checked. Plant missing output, competing producer, relocated
    # output and detached consumer IDs/args independently.
    name_index = {name: index for index, name in enumerate(CLAIMS)}
    for contract in CONTRACTS:
        producer = name_index[contract]
        own_output = directory + contract
        own_identifier = paths[own_output]
        # Exempt the one validated output argument position, never the path
        # itself. A bare/other-selector duplicate, repeated or malformed
        # output selector, or self dependency must still be rejected.
        refused(lambda bad, i=producer, p=own_output: params(bad, i).append(p),
                "bare or incorrectly selected contracts argument")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).extend(["--interface", p]),
                "bare or incorrectly selected contracts argument")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).extend(["--output", p]),
                "missing or repeated proof flag --output")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).append("--output=" + p),
                "malformed proof flag --output")
        refused(lambda bad, i=producer: params(bad, i).__setitem__(
            params(bad, i).index("--output"), "--contracts"),
                "missing or repeated proof flag --output")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).__setitem__(
            params(bad, i).index("--output") + 1, "detached/" + Path(p).name),
                "wrong crate, output or test theorem selection")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).extend(["--contracts", p]),
                "missing declared input or manufactured source")
        refused(lambda bad, i=producer, v=own_identifier:
                bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(v),
                "unselected or detached declared contracts input")

        def select_self(bad, i=producer, p=own_output, v=own_identifier):
            params(bad, i).extend(["--contracts", p])
            bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(v)

        refused(select_self, "missing, competing or unexpected local proof input")
        for side in CONTRACT_SIDES:
            path = own_output + side
            refused(lambda bad, i=producer, p=path: params(bad, i).extend(["--interface", p]),
                    "missing, repeated or detached local proof argument")
            refused(lambda bad, i=producer, v=paths[path]:
                    bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(v),
                    "missing, competing or unexpected local proof input")
        for side in ("", *CONTRACT_SIDES):
            path = directory + contract + side
            identifier = paths[path]
            refused(lambda bad, i=producer, v=identifier:
                    bad["actions"][i]["outputIds"].remove(v))
            refused(lambda bad, v=identifier:
                    bad["actions"][3]["outputIds"].append(v))
            def move_output(bad, i=producer, v=identifier):
                bad["actions"][i]["outputIds"].remove(v)
                bad["actions"][3]["outputIds"].append(v)
            refused(move_output)
            refused(lambda bad, i=producer, v=identifier:
                    bad["actions"][i]["outputIds"].append(v))
            refused(lambda bad, v=identifier, p=path:
                    bad["pathFragments"][v - 1].__setitem__("label", "detached/" + Path(p).name))

    for name, (contract, sides) in LOCAL_READS.items():
        index = name_index[name]
        path = directory + contract
        refused(lambda bad, i=index, p=path: remove_input(bad, i, p))
        refused(lambda bad, i=index, p=path: params(bad, i).remove(p))
        refused(lambda bad, i=index, p=path: detach_contract_selector(bad, i, p))
        refused(lambda bad, i=index, p=path: params(bad, i).extend(["--contracts", p]))
        refused(lambda bad, i=index, p=path: params(bad, i).append("--contracts=" + p))
        refused(lambda bad, i=index, p=path: params(bad, i).__setitem__(
            params(bad, i).index(p), "detached/" + Path(p).name))
        for side in sides:
            side_path = path + side
            refused(lambda bad, i=index, p=side_path: remove_input(bad, i, p))
            refused(lambda bad, i=index, p=side_path: params(bad, i).append(p))
        for wrong in CONTRACTS:
            if wrong != contract:
                refused(lambda bad, i=index, p=directory + wrong:
                        bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(paths[p]))

    for contract in CONTRACTS:
        for side in ("", *CONTRACT_SIDES):
            path = directory + contract + side
            refused(lambda bad, p=path:
                    bad["depSetOfFiles"][2]["directArtifactIds"].append(paths[p]))
            refused(lambda bad, p=path: params(bad, 1).extend(["--contracts", p]))
    # A detached side-input ID with the same spelling is not the selected
    # producer's output. Duplicating the path under another artifact ID
    # must also be refused if only the canonical path is consumed.
    def duplicate_identity(bad, path):
        identifier = len(bad["artifacts"]) + 1
        bad["artifacts"].append({"id": identifier, "pathFragmentId": paths[path]})

    refused(lambda bad: duplicate_identity(bad, directory + "fang.contracts.below"))
    refused(lambda bad: duplicate_identity(bad, directory + "fang.tests.contracts"))
    external_contract = directory + "external/rattle+/library/std/std.contracts"
    refused(lambda bad: bad["actions"][-1].__setitem__("mnemonic", "FileWrite"))
    refused(lambda bad: bad["targets"][-1].__setitem__("label", "//:unrelated"))
    refused(lambda bad: remove_input(bad, 0, external_contract))
    # Detach the external selector separately from the local selection,
    # use a wrong selector, or leave the declared input wholly unselected.
    refused(lambda bad: detach_contract_selector(bad, 0, external_contract))
    refused(lambda bad: params(bad, 0).__setitem__(
        params(bad, 0).index(external_contract) - 1, "--interface"))
    refused(lambda bad: remove_contract_selection(bad, 0, external_contract))
    refused(lambda bad: params(bad, 0).append(external_contract))
    refused(lambda bad: params(bad, 0).append(
        directory + "external/rattle+/library/unselected.contracts"))
    refused(lambda bad: params(bad, 0).extend(["--contracts", external_contract]))
    refused(lambda bad: params(bad, 3).extend(["--contracts", directory + "fang.theorem"]))
    refused(lambda bad: params(bad, 0).extend(["--contracts", directory + "fang.contracts.records"]))
    # Exact support producers and role-specific external contract sides.
    # All mutations are isolated, and each requires its exact intended
    # rejection rather than any unrelated AssertionError.
    def maker_for(bad, path):
        return next(action for action in bad["actions"] if paths[path] in action["outputIds"])

    def wrong_maker_owner(bad, path):
        maker_for(bad, path)["targetId"] = bad["actions"][0]["targetId"]

    def remove_maker_input(bad, output, input_path):
        maker = maker_for(bad, output)
        identifier = paths[input_path]
        for dep in bad["depSetOfFiles"]:
            if dep["id"] in maker["inputDepSetIds"] and identifier in dep["directArtifactIds"]:
                dep["directArtifactIds"].remove(identifier)
                return
        raise ValueError("fixture maker input missing")

    checked, hashes = logic + "checked_logic", logic + "logic.hashes"
    linux_checked, linux_hashes = logic + "checked_linux_logic", logic + "linux_logic.hashes"
    for path in (compiler, checked, hashes, linux_checked, linux_hashes):
        reason = "wrong or detached exact artifact producer " + path
        refused(lambda bad, p=path: wrong_maker_owner(bad, p), reason, exact=True)
        refused(lambda bad, p=path: bad["actions"].remove(maker_for(bad, p)), reason, exact=True)
        refused(lambda bad, p=path: duplicate_identity(bad, p),
                "missing or competing artifact identity " + path, exact=True)
    for name in CLAIMS:
        path = directory + name + ".cache"
        refused(lambda bad, p=path: duplicate_identity(bad, p),
                "wrong or detached same-producer side artifact " + path, exact=True)
    for path in (compiler, checked, hashes, linux_checked, linux_hashes):
        refused(lambda bad, p=path: maker_for(bad, p).__setitem__("mnemonic", "FileWrite"),
                "wrong or detached exact artifact producer " + path, exact=True)
    compiler_source = "external/rattle+/build/rattle"
    refused(lambda bad: remove_maker_input(bad, compiler, compiler_source),
            "missing declared input or manufactured source " + compiler_source, exact=True)
    refused(lambda bad: maker_for(bad, hashes)["outputIds"].append(paths[compiler_source]),
            "missing declared input or manufactured source " + compiler_source, exact=True)
    for output, input_path in ((checked, compiler), (checked, hashes),
                               (linux_checked, compiler), (linux_checked, linux_hashes),
                               (linux_checked, checked)):
        refused(lambda bad, p=output, v=input_path: remove_maker_input(bad, p, v),
                "missing declared input or manufactured source " + input_path, exact=True)

    def wrong_external_command(bad, path, flag, replacement):
        words = maker_for(bad, path)["arguments"]
        words[words.index(flag)+1] = replacement

    # Exercise exact same-maker side outputs and role-specific consumption
    # for each real standard crate, not just one representative basename.
    for crate in sorted(STD_CONTRACTS):
        path = directory + "external/rattle+/library/" + crate + "/" + crate + ".contracts"
        refused(lambda bad, p=path: wrong_maker_owner(bad, p),
                "wrong or detached exact artifact producer " + path, exact=True)
        refused(lambda bad, p=path: wrong_external_command(bad, p, "--crate-name", "unrelated"),
                "detached external contracts command/compiler/logic for fang.theorem", exact=True)
        refused(lambda bad, p=path: wrong_external_command(bad, p, "--checked-logic", linux_checked),
                "detached external contracts command/compiler/logic for fang.theorem", exact=True)
        for side in (*CONTRACT_SIDES, ".cache"):
            side_path = path + side
            reason = "wrong or detached same-producer side artifact " + side_path
            refused(lambda bad, p=path, v=side_path: maker_for(bad, p)["outputIds"].remove(paths[v]),
                    reason, exact=True)
            refused(lambda bad, v=side_path: maker_for(bad, compiler)["outputIds"].append(paths[v]),
                    reason, exact=True)
            refused(lambda bad, p=side_path: duplicate_identity(bad, p), reason, exact=True)

        def omit_external_contract_and_side(bad, p=path):
            remove_contract_selection(bad, 0, p)
            remove_input(bad, 0, p)
            remove_input(bad, 0, p + ".below")
        refused(omit_external_contract_and_side,
                "wrong exact pinned external contracts selection for fang.theorem", exact=True)

        for index, name in enumerate(CLAIMS):
            step = CLAIMS[name][2]
            if step == "verdict":
                wrong = (*CONTRACT_SIDES, ".cache")
            else:
                required = ".layouts" if step == "typing" else ".below"
                required_path = path + required
                refused(lambda bad, i=index, p=required_path: remove_input(bad, i, p),
                        "missing declared input or manufactured source " + required_path, exact=True)
                wrong = tuple(side for side in (*CONTRACT_SIDES, ".cache") if side != required)
                # Even a legitimate side input must not be a bare/selected
                # argv word; the pinned prover supplies it only as input.
                refused(lambda bad, i=index, p=required_path: params(bad, i).append(p),
                        "unexpected private contracts side input or argument for " + name, exact=True)
            for side in wrong:
                side_path = path + side
                refused(lambda bad, i=index, p=side_path:
                        bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(paths[p]),
                        "unexpected private contracts side input or argument for " + name, exact=True)
                refused(lambda bad, i=index, p=side_path: params(bad, i).extend(["--interface", p]),
                        "unexpected private contracts side input or argument for " + name, exact=True)
    # Each hash stage uses its real source inventory, shell command,
    # named root and predecessor. Reject correlated omission of a source
    # AND its declaration, not just independent command detachment.
    roots = logic_root_specs("rattle+", True)
    names = tuple(roots)
    script = "external/rattle+/bazel/hash_library.sh"
    previous = None
    def shell_edit(bad, path, transform):
        words = maker_for(bad, path)["arguments"]
        i = next(i for i, word in enumerate(words) if word.startswith("set -e\nexec > " + path + "\n"))
        words[i] = transform(words[i])
    def add_maker_input(bad, output, path):
        maker = maker_for(bad, output)
        dep, = [dep for dep in bad["depSetOfFiles"] if dep["id"] in maker["inputDepSetIds"]]
        dep["directArtifactIds"].append(paths[path])

    for role, added in (("compiler_logic", names[:16]), ("stated_logic", names[16:37]),
                        ("logic", names[37:41]), ("linux_logic", names[41:])):
        path = logic + role + ".hashes"
        name = added[0]
        place = roots[name]
        rel = PINNED_LOGIC_SOURCES[name][0]
        source = place + "/" + rel
        refused(lambda bad, p=path: wrong_maker_owner(bad, p),
                "wrong or detached exact artifact producer " + path, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p).__setitem__("mnemonic", "FileWrite"),
                "wrong or detached exact artifact producer " + path, exact=True)
        refused(lambda bad, p=path: remove_maker_input(bad, p, script),
                "missing declared input or manufactured source " + script, exact=True)
        refused(lambda bad, p=path, v=source: remove_maker_input(bad, p, v),
                "missing declared input or manufactured source " + source, exact=True)
        refused(lambda bad, p=path: add_maker_input(bad, p, p),
                "wrong exact logical hash producer output role " + role, exact=True)
        refused(lambda bad, p=path: shell_edit(bad, p, lambda word: word.replace("set -e", "set +e", 1)),
                "wrong exact logical hash action shell " + role, exact=True)
        for offset, replacement in ((0, "/bin/false"), (1, "-n")):
            refused(lambda bad, p=path, i=offset, v=replacement:
                    maker_for(bad, p)["arguments"].__setitem__(i, v),
                    "wrong exact logical hash action shell " + role, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].insert(2, "exit 0"),
                "wrong exact logical hash action shell " + role, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].append("ignored"),
                "wrong exact logical hash action shell " + role, exact=True)
        refused(lambda bad, p=path: shell_edit(bad, p, lambda word: "\n".join(word.splitlines()[:-1])),
                "wrong exact logical hash root count " + role, exact=True)
        refused(lambda bad, p=path, n=name, v=place: shell_edit(
                    bad, p, lambda word: word.replace(" " + n + " '" + v + "' ", " decoy '" + v + "' ", 1)),
                "wrong exact named logical hash root " + name, exact=True)
        def drop_pinned_source(bad, p=path, source_path=source, root=place, relpath=rel):
            remove_maker_input(bad, p, source_path)
            def change(word):
                lines = word.splitlines()
                i = next(i for i, line in enumerate(lines) if " '" + root + "' " in line)
                prefix, suffix = lines[i].split(" '" + root + "' ", 1)
                values = suffix.split(" ")
                values.remove(relpath)
                lines[i] = prefix + " '" + root + "' " + " ".join(values)
                return "\n".join(lines)
            shell_edit(bad, p, change)
        refused(drop_pinned_source, "wrong exact pinned logical root source inventory " + name, exact=True)
        if previous is not None:
            refused(lambda bad, p=path, v=previous: remove_maker_input(bad, p, v),
                    "detached exact logical hash predecessor " + role, exact=True)
            refused(lambda bad, p=path, v=previous: shell_edit(
                        bad, p, lambda word: word.replace("cat " + v + "\n", "cat decoy\n", 1)),
                    "detached exact logical hash predecessor " + role, exact=True)
        else:
            refused(lambda bad, p=path: add_maker_input(bad, p, logic + "stated_logic.hashes"),
                    "unexpected compiler logical hash predecessor", exact=True)
        previous = path

    for linux in (False, True):
        role = "checked_linux_logic" if linux else "checked_logic"
        path = logic + role
        first = next(iter(roots))
        source = roots[first] + "/" + PINNED_LOGIC_SOURCES[first][0]
        def checked_wrong_root(bad, p=path):
            words = maker_for(bad, p)["arguments"]
            i = words.index("--logic")
            words[i+1] += "/decoy"
        refused(checked_wrong_root, "wrong exact checked logic roots or source inputs " + role, exact=True)
        refused(lambda bad, p=path, v=source: remove_maker_input(bad, p, v),
                "wrong exact checked logic roots or source inputs " + role, exact=True)
        def corrupt_checked_exec(bad, p=path):
            words = maker_for(bad, p)["arguments"]
            i = next(i for i, word in enumerate(words) if 'exec ' + compiler + ' "$@"' in word)
            words[i] = words[i].replace('exec ' + compiler + ' "$@"', 'exec decoy "$@"', 1)
        refused(corrupt_checked_exec, "checked logic does not use exact compiler " + role, exact=True)
        for offset, replacement in ((0, "/bin/false"), (1, "-n"), (3, "not-empty")):
            refused(lambda bad, p=path, i=offset, v=replacement:
                    maker_for(bad, p)["arguments"].__setitem__(i, v),
                    "checked logic does not use exact compiler " + role, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].__setitem__(
                    2, maker_for(bad, p)["arguments"][2].replace("exec ", "# exec ", 1)),
                "checked logic does not use exact compiler " + role, exact=True)
        shell_rejection = ("checked Linux logic does not copy exact checked base" if linux else
                           "checked logic does not use exact compiler " + role)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].__setitem__(
                    2, "exit 0\n" + maker_for(bad, p)["arguments"][2]), shell_rejection, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].__setitem__(
                    2, maker_for(bad, p)["arguments"][2].replace("set -e", "set +e", 1)),
                shell_rejection, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].__setitem__(4, "decoy"),
                "wrong exact checked logic compiler arguments " + role, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].append("--only"),
                "wrong exact checked logic compiler arguments " + role, exact=True)
        refused(lambda bad, p=path: maker_for(bad, p)["arguments"].__setitem__(
                    maker_for(bad, p)["arguments"].index("--threads") + 1, "1"),
                "wrong exact checked logic compiler arguments " + role, exact=True)
        if linux:
            def corrupt_checked_copy(bad, p=path):
                words = maker_for(bad, p)["arguments"]
                i = next(i for i, word in enumerate(words) if "cp -RL " + checked + "/. " + p in word)
                words[i] = words[i].replace("cp -RL " + checked + "/. " + p, "cp -RL decoy/. " + p, 1)
            refused(corrupt_checked_copy, "checked Linux logic does not copy exact checked base", exact=True)

    for index, name in enumerate(CLAIMS):
        first = next(iter(roots))
        source = roots[first] + "/" + PINNED_LOGIC_SOURCES[first][0]
        refused(lambda bad, i=index, v=source: remove_input(bad, i, v),
                "detached exact checked logical sources " + name, exact=True)
        def corrupt_selected_root(bad, i=index):
            words = params(bad, i)
            words[words.index("--logic") + 1] += "/decoy"
        refused(corrupt_selected_root, "wrong exact named logic root selection " + name, exact=True)
        if CLAIMS[name][2] != "verdict":
            linux_source = roots["RattleLinuxHost"] + "/" + PINNED_LOGIC_SOURCES["RattleLinuxHost"][0]
            refused(lambda bad, i=index, v=linux_source:
                    bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(paths[v]),
                    "unexpected or extra logical source input " + name, exact=True)
    for crate in sorted(STD_CONTRACTS):
        path = directory + "external/rattle+/library/" + crate + "/" + crate + ".contracts"
        first = next(iter(roots))
        source = roots[first] + "/" + PINNED_LOGIC_SOURCES[first][0]
        refused(lambda bad, p=path, v=source: remove_maker_input(bad, p, v),
                "detached exact checked logical sources " + crate + ".contracts", exact=True)
        def corrupt_external_root(bad, p=path):
            words = maker_for(bad, p)["arguments"]
            words[words.index("--logic") + 1] += "/decoy"
        refused(corrupt_external_root, "wrong exact named logic root selection " + crate + ".contracts", exact=True)
    print("Finite pinned logical chain fixtures cover exact four hash stages, checked logic and all selected consumers", flush=True)

    # Exact same-target publication/source edge, not any copy command
    # containing the right-looking executable name.
    publish_path = directory + "protocol_test_harness"
    verdict_path = publish_path + ".verdict"
    source_path = directory + "fang.theorem"
    missing = "missing or competing exact native publication"
    wrong_maker = "wrong or detached exact artifact producer " + publish_path
    wrong_output = "wrong exact native publication output or configured owner"
    wrong_source = "native publication source is not exact proved verdict"
    wrong_command = "wrong exact native publication command"
    refused(lambda bad: bad["actions"].remove(maker_for(bad, publish_path)), missing, exact=True)
    refused(lambda bad: maker_for(bad, publish_path)["outputIds"].clear(), missing, exact=True)
    refused(lambda bad: duplicate_identity(bad, publish_path), missing, exact=True)
    refused(lambda bad: wrong_maker_owner(bad, publish_path), wrong_maker, exact=True)
    refused(lambda bad: maker_for(bad, publish_path).__setitem__("mnemonic", "FileWrite"), wrong_maker, exact=True)

    def wrong_configured_owner(bad):
        action = maker_for(bad, publish_path)
        target_id = len(bad["targets"]) + 1
        bad["targets"].append({"id": target_id, "label": "//:protocol_test_harness"})
        action["targetId"] = target_id
    refused(wrong_configured_owner, wrong_output, exact=True)

    def extra_publish_output(bad, competing=False):
        action = maker_for(bad, publish_path)
        identifier = len(bad["artifacts"]) + 1
        frag = len(bad["pathFragments"]) + 1
        path = ("bazel-out/decoy/bin/protocol_test_harness" if competing else
                directory + "unexpected-publication-output")
        bad["pathFragments"].append({"id": frag, "label": path})
        bad["artifacts"].append({"id": identifier, "pathFragmentId": frag})
        action["outputIds"].append(identifier)
    refused(extra_publish_output, wrong_output, exact=True)
    refused(lambda bad: extra_publish_output(bad, competing=True), missing, exact=True)
    refused(lambda bad: remove_maker_input(bad, publish_path, verdict_path), wrong_source, exact=True)
    refused(lambda bad: add_maker_input(bad, publish_path, publish_path), wrong_source, exact=True)
    refused(lambda bad: add_maker_input(bad, publish_path, source_path), wrong_source, exact=True)

    def substitute_verdict(bad):
        remove_maker_input(bad, publish_path, verdict_path)
        add_maker_input(bad, publish_path, source_path)
        maker_for(bad, publish_path)["arguments"][-2] = source_path
    refused(substitute_verdict, wrong_source, exact=True)
    for offset, replacement in ((0, "/bin/false"), (1, "-n"), (2, '# cp "$1" "$2"'),
                                (2, 'cp "$1" "$2"; true'), (3, "not-empty"),
                                (4, source_path), (5, directory + "substituted-output")):
        refused(lambda bad, i=offset, v=replacement:
                maker_for(bad, publish_path)["arguments"].__setitem__(i, v), wrong_command, exact=True)
    refused(lambda bad: maker_for(bad, publish_path)["arguments"].append("ignored"), wrong_command, exact=True)
    refused(lambda bad: maker_for(bad, publish_path)["arguments"].pop(3), wrong_command, exact=True)
    print("Finite native publication graph controls reject substituted source, output, owner and shell invocation", flush=True)

    def detached_ledger(bad):
        identifier = len(bad["artifacts"]) + 1
        fragment = len(bad["pathFragments"]) + 1
        bad["pathFragments"].append({"id": fragment,
                                     "label": directory + "protocol_test_harness.verdict.axioms"})
        bad["artifacts"].append({"id": identifier, "pathFragmentId": fragment})
    refused(detached_ledger)
    refused(lambda bad: params(bad, 5).remove("--no-fallback"))
    refused(lambda bad: params(bad, 5).append("--no-fallback"))
    refused(lambda bad: params(bad, 5).append("--no-fallback=bad"))
    refused(lambda bad: bad["actions"].append(copy.deepcopy(bad["actions"][0])))
    refused(lambda bad: bad["actions"][0]["paramFiles"].append(
        copy.deepcopy(bad["actions"][0]["paramFiles"][0])))
    refused(lambda bad: bad["targets"][0].__setitem__("label", "//:wrong"))
    print("Finite graph fixtures reject missing/detached/repeated contracts producers, side inputs and flags, "
          "wrong selection, prohibited proof flags, and duplicate claims", flush=True)


def publication_byte_controls():
    # A finite checker fixture only; the original hosted graph check and
    # every successful actual uncached native positive compare real outputs.
    import copy

    with tempfile.TemporaryDirectory(prefix="fang-publish-compare-fixture-") as raw:
        directory = Path(raw)
        output = directory / "bazel-out" / "k8-fastbuild" / "bin"
        output.mkdir(parents=True)
        alias = directory / "bazel-bin"
        alias.symlink_to(output, target_is_directory=True)
        verdict = output / "protocol_test_harness.verdict"
        published = output / "protocol_test_harness"
        body = b"\x7fELF synthetic exact comparison fixture"
        verdict.write_bytes(body)
        published.write_bytes(body)
        published.chmod(0o700)
        record = {"output": "bazel-out/k8-fastbuild/bin/protocol_test_harness.verdict",
                  "output_id": 41,
                  "exact_native_publication": {
                      "output": "bazel-out/k8-fastbuild/bin/protocol_test_harness", "output_id": 42,
                      "verdict_input": "bazel-out/k8-fastbuild/bin/protocol_test_harness.verdict",
                      "verdict_input_id": 41}}
        expected = {"byte_equal": True, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        if require_published_bytes(directory, record) != expected or require_published_bytes(directory) != expected:
            raise AssertionError("valid comparison fixture did not produce byte evidence")

        def refused(reason, selected=record):
            try:
                require_published_bytes(directory, selected)
            except AssertionError as rejected:
                if str(rejected) != reason:
                    raise AssertionError("publication comparison fixture rejected for the wrong reason") from rejected
            else:
                raise AssertionError("malformed publication comparison accepted")

        for key, value in (("output", "bazel-out/decoy/bin/protocol_test_harness"),
                           ("verdict_input", "bazel-out/k8-fastbuild/bin/decoy.verdict"),
                           ("verdict_input_id", 99), ("output_id", 41)):
            bad = copy.deepcopy(record)
            bad["exact_native_publication"][key] = value
            refused("wrong exact on-disk native publication association", bad)

        published.write_bytes(body[:-1] + b"!")
        refused("native published bytes differ from proved verdict")
        refused("native published bytes differ from proved verdict", None)
        published.write_bytes(body[:-1])
        refused("native published bytes differ from proved verdict")
        published.write_bytes(body)
        published.chmod(0o600)
        refused("native published output is not executable")
        published.chmod(0o700)
        verdict.write_bytes(b"")
        published.write_bytes(b"")
        refused("empty native publication")
        verdict.write_bytes(body)
        published.write_bytes(body)
        published.unlink()
        refused("native publication output missing or invalid", None)
        refused("native publication alias is not exact configured graph artifact")
        published.symlink_to(verdict)
        refused("native publication output missing or invalid", None)
        refused("native publication alias is not exact configured graph artifact")
        published.unlink()
        published.mkdir()
        refused("native publication output is not regular", None)
        published.rmdir()
        published.write_bytes(body)
        published.chmod(0o700)

        # Both alias files exist and compare equal but are not the exact
        # configured graph files. They cannot certify publication.
        decoy = directory / "decoy"
        decoy.mkdir()
        (decoy / verdict.name).write_bytes(body)
        (decoy / published.name).write_bytes(body)
        (decoy / published.name).chmod(0o700)
        alias.unlink()
        alias.symlink_to(decoy, target_is_directory=True)
        refused("native publication alias is not exact configured graph artifact")
        alias.unlink()
        alias.symlink_to(output, target_is_directory=True)
        if require_published_bytes(directory, record) != expected:
            raise AssertionError("restored publication comparison fixture did not pass")
    print("Finite publication byte controls reject mismatch, missing, symlink, nonregular, empty, "
          "nonexecuting and substituted graph artifacts", flush=True)


def main(report_path=None):
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    receipt = {"schema": 1, "role": "readiness-identity", "policy": BOUNDS.as_posix(),
               "snapshot_sha256": hashlib.sha256(snapshot).hexdigest(), "mutations": []}
    with tempfile.TemporaryDirectory(prefix="fang-readiness-identity-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        bounds = work / BOUNDS
        original_bytes = bounds.read_bytes()
        original = original_bytes.decode("utf-8")
        receipt["original_policy_sha256"] = hashlib.sha256(original_bytes).hexdigest()

        def require_snapshot(expected):
            if bounds.read_bytes() != expected:
                raise AssertionError("readiness identity fixture bytes differ from the expected snapshot")

        def install(expected):
            bounds.write_bytes(expected)
            require_snapshot(expected)

        def positive(slot, expected):
            require_snapshot(expected)
            built = build(work)
            if built.returncode != 0:
                raise AssertionError("readiness identity positive guard did not prove")
            require_snapshot(expected)
            passed = {"policy_sha256": hashlib.sha256(expected).hexdigest(),
                      "build_exit": built.returncode,
                      "build_decoded_log_sha256": hashlib.sha256(built.stdout.encode("utf-8")).hexdigest()}
            if test(work, evidence=passed).returncode != 0:
                raise AssertionError("readiness identity positive guard did not pass actual native tests")
            require_snapshot(expected)
            receipt[slot] = passed

        try:
            equivalent_bytes = replace_one(original, *EQUIVALENT).encode("utf-8")
            install(equivalent_bytes)
            positive("equivalent", equivalent_bytes)
            print("equivalent readiness identity guard accepted by native tests", flush=True)
            for index, (name, old, new) in enumerate(CASES):
                mutated = replace_one(original, old, new).encode("utf-8")
                install(mutated)
                print(f"{name}: {old!r} -> {new!r}", flush=True)
                rejected = build(work, negative=True)
                owner_diagnostics = require_rejection(rejected, name)
                require_snapshot(mutated)
                receipt["mutations"].append({
                    "index": index, "name": name, "policy_sha256": hashlib.sha256(mutated).hexdigest(),
                    "compiler_exit": rejected.returncode, "owners": sorted(owner_diagnostics),
                    "owner_diagnostics": owner_diagnostics, "diagnostic_count": sum(owner_diagnostics.values()),
                    "decoded_log_sha256": hashlib.sha256(rejected.stdout.encode("utf-8")).hexdigest(),
                })
                print(f"both production and test theorem reject {name}: {old!r}", flush=True)
                install(original_bytes)
            require_snapshot(original_bytes)
            positive("restored", original_bytes)
            print("restored original readiness identity accepted by native tests", flush=True)
        finally:
            try:
                install(original_bytes)
            finally:
                subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)
    if report_path is not None:
        # Receipt produced only after every original control returned and
        # the disposable original policy was restored. Content is limited
        # to fixed roles/statuses and exact hashes, never raw compiler logs.
        with report_path.open("x", encoding="utf-8") as file:
            file.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--proof-graph", type=Path)
    group.add_argument("--graph-fixtures", action="store_true")
    group.add_argument("--shard-report", type=Path)
    group.add_argument("--native-log", type=Path)
    parser.add_argument("--proof-report", type=Path)
    args = parser.parse_args()
    if (args.proof_graph is None) != (args.proof_report is None):
        parser.error("--proof-graph and --proof-report must be used together")
    if args.proof_graph is not None:
        check_graph(args.proof_graph, args.proof_report)
    elif args.graph_fixtures:
        check_graph_fixtures()
        diagnostic_controls()
        publication_byte_controls()
        native_inventory_controls()
    elif args.native_log is not None:
        # The hosted workflow's pipefail has already required the actual
        # Bazel process exit status to be zero before this tool is invoked.
        run = subprocess.CompletedProcess([], 0, args.native_log.read_text(encoding="utf-8"))
        print(f"Verified the exact {require_native_inventory(run)} native protocol cases", flush=True)
        native_log_controls(run)
    else:
        main(args.shard_report)
