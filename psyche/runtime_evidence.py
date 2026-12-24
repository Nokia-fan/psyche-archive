"""Read-only business observations, separate from capability/certification claims."""
import time


def business_snapshot(orchestrator):
    """Count durable facts without exporting conversations, scripts or paths.

    Verified predicates describe individual pinned inputs, never general
    learning or a completed soak. Missing tables/errors are kept explicitly.
    A single SQLite read transaction keeps cross-table projections consistent.
    """
    result = {'schema_version': 1, 'sampled_at': time.time(),
              'scope': 'durable_business_observation_not_acceptance',
              'source_at_construction': getattr(orchestrator, 'loaded_source_fingerprint', None),
              'candidates': None, 'deliberations': None, 'experiments': None,
              'verified_goal_chains': None, 'actions': None, 'model_calls': None,
              'learning_clues': None, 'association_applications': None,
              'budget': None, 'errors': []}
    cognition = getattr(orchestrator, 'cognition', None)
    result['ongoing_cognition'] = {'enabled': bool(cognition and cognition.enabled),
        'worker_alive': bool(cognition and cognition.thread and cognition.thread.is_alive()),
        'last_error': getattr(cognition, 'last_error', None)}
    try:
        with orchestrator.db._get_connection() as conn:
            conn.execute('BEGIN')
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

            def grouped(table, column):
                if table not in tables:
                    result['errors'].append('missing_table:' + table)
                    return None
                # All identifiers below are source-owned constants.
                return {row[0]: row[1] for row in conn.execute(
                    f'SELECT {column},COUNT(*) FROM {table} GROUP BY {column}')}

            for key, table, column in (
                ('own_thoughts', 'cognitive_notes', 'session_id'),
                ('conceptual_memory', 'qq_episodic_memory', 'extraction'),
                ('cognitive_memory_jobs', 'cognitive_memory_jobs', 'status'),
                ('candidates', 'runtime_experience_candidates', 'state'),
                ('deliberations', 'deliberation_tasks', 'status'),
                ('experiments', 'runtime_experiments', 'state'),
                ('actions', 'actions', 'status'),
                ('model_calls', 'model_calls', 'status'),
                ('learning_clues', 'learning_clues', 'status'),
            ):
                result[key] = grouped(table, column)
            required = {'runtime_experiments', 'motivation_episodes', 'evidences',
                        'runtime_experience_candidates', 'runtime_experience_events'}
            if required.issubset(tables):
                result['verified_goal_chains'] = {row[0]: row[1] for row in conn.execute('''
                    SELECT e.predicate,COUNT(DISTINCT e.experiment_id)
                    FROM runtime_experiments e
                    JOIN motivation_episodes m ON m.motivation_id=e.motivation_id
                    JOIN evidences p ON p.evidence_id=e.experiment_id AND p.session_id=e.session_id
                    JOIN runtime_experience_candidates c ON c.deliberation_id=e.task_id
                    JOIN runtime_experience_events j ON j.seq=c.event_seq AND j.session_id=e.session_id
                    WHERE e.state='verified' AND m.state='satisfied' AND p.verified=1
                        AND e.execution_id IS NOT NULL AND e.output_sha256 IS NOT NULL
                        AND json_extract(m.expected_outcome_json,'$.predicate_type')='verified_experiment'
                        AND json_extract(m.expected_outcome_json,'$.experiment_id')=e.experiment_id
                        AND json_extract(m.scope_json,'$.session_id')=e.session_id
                        AND json_extract(j.payload_json,'$.source_event_id')=e.source_event_id
                        AND c.state!='invalidated'
                    GROUP BY e.predicate''')}
            else:
                result['errors'].append('missing_business_chain_tables')
            if 'association_applications' in tables:
                result['association_applications'] = {
                    'recorded': conn.execute('SELECT COUNT(*) FROM association_applications').fetchone()[0],
                    'scope': 'recorded applications; not independent transfer verification'}
            else:
                result['errors'].append('missing_table:association_applications')
            if 'budget_reservations' in tables:
                result['budget'] = [dict(row) for row in conn.execute('''
                    SELECT category,status,COUNT(*) AS reservations,
                        SUM(COALESCE(actual_units,reserved_units)) AS accounted_units
                    FROM budget_reservations GROUP BY category,status''')]
            else:
                result['errors'].append('missing_table:budget_reservations')
    except Exception as exc:
        # No raw SQL/exception text: it may contain source data or local paths.
        result['errors'].append(type(exc).__name__)
    return result
