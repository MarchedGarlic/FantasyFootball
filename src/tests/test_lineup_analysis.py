#!/usr/bin/env python3
"""Unit tests for src/lineup_analysis.py's optimal-lineup solve and its wiring into
calculate_manager_grades() (CLAUDE.md section 4.6)."""

from src.lineup_analysis import (
    calculate_lineup_efficiency,
    compute_optimal_lineup_points,
    starting_slots_from_roster_positions,
)
from src.trade_analysis import calculate_manager_grades


POSITIONS = {'qb1': 'QB', 'rb1': 'RB', 'rb2': 'RB', 'wr1': 'WR', 'wr2': 'WR', 'te1': 'TE'}


def test_starting_slots_drop_bench_ir_and_taxi():
    assert starting_slots_from_roster_positions(
        ['QB', 'RB', 'WR', 'FLEX', 'BN', 'BN', 'IR', 'TAXI']
    ) == ['QB', 'RB', 'WR', 'FLEX']


def test_optimal_solve_beats_greedy_flex_fill():
    # A greedy "best player into the first slot they fit" pass would put rb1 (20) in FLEX,
    # leaving the RB slot to rb2 (5) - the real optimum is rb1 at RB and wr2 (15) at FLEX.
    slots = ['FLEX', 'RB', 'WR']
    points = {'rb1': 20.0, 'rb2': 5.0, 'wr1': 18.0, 'wr2': 15.0}
    optimal, assignment = compute_optimal_lineup_points(list(points), points, POSITIONS, slots)
    assert optimal == 53.0
    assert assignment['RB'] == 'rb1'
    assert {assignment['FLEX'], assignment['WR']} == {'wr1', 'wr2'}


def test_efficiency_skips_unplayed_placeholder_weeks():
    roster_to_manager = {1: 'u1'}
    all_players = {pid: {'position': pos} for pid, pos in POSITIONS.items()}
    all_weekly_matchups = {
        1: [{'roster_id': 1, 'points': 30.0, 'starters': ['qb1', 'rb2'],
             'players': ['qb1', 'rb1', 'rb2'],
             'players_points': {'qb1': 20.0, 'rb1': 15.0, 'rb2': 10.0}}],
        # Sleeper's future-week shape: every player pre-filled with 0.0.
        2: [{'roster_id': 1, 'points': 0.0, 'starters': ['qb1', 'rb2'],
             'players': ['qb1', 'rb1', 'rb2'],
             'players_points': {'qb1': 0.0, 'rb1': 0.0, 'rb2': 0.0}}],
    }
    result = calculate_lineup_efficiency(all_weekly_matchups, roster_to_manager, all_players, ['QB', 'RB', 'BN'])
    assert list(result['u1']) == [1]
    week1 = result['u1'][1]
    assert week1['optimal_points'] == 35.0
    assert week1['points_left_on_bench'] == 5.0
    assert abs(week1['efficiency'] - 30.0 / 35.0) < 1e-9


def test_manager_grades_use_lineup_data_and_respect_weeks_range():
    user_lookup = {'u1': {'display_name': 'A'}, 'u2': {'display_name': 'B'}}
    team_power_data = {
        'u1': {'weekly_power_ratings': {1: 100, 2: 110, 3: 120}},
        'u2': {'weekly_power_ratings': {1: 100, 2: 110, 3: 120}},
    }
    # Lineup data only covers weeks 1-2. The per-week loop must still run over the real `weeks`
    # range passed in (1-3), not get shadowed by a manager's lineup-week keys.
    lineup = {
        'u1': {1: {'efficiency': 1.0}, 2: {'efficiency': 0.95}},
        'u2': {1: {'efficiency': 0.80}, 2: {'efficiency': 0.75}},
    }
    grades = calculate_manager_grades(
        [], [], team_power_data, {}, user_lookup,
        weeks=[1, 2, 3], lineup_efficiency_data=lineup,
    )
    assert set(grades['u1']['weekly_grades']) == {1, 2, 3}
    assert abs(grades['u1']['lineup_efficiency_pct'] - 0.975) < 1e-9
    assert abs(grades['u2']['lineup_efficiency_pct'] - 0.775) < 1e-9
    assert grades['u1']['lineup_performance'] > 5.0 > grades['u2']['lineup_performance']
    assert grades['u1']['overall_grade'] > grades['u2']['overall_grade']


def test_manager_grades_without_lineup_data_stay_neutral():
    user_lookup = {'u1': {'display_name': 'A'}}
    team_power_data = {'u1': {'weekly_power_ratings': {1: 100}}}
    grades = calculate_manager_grades([], [], team_power_data, {}, user_lookup, weeks=[1])
    assert grades['u1']['lineup_efficiency_pct'] == 0.0
    assert grades['u1']['lineup_performance'] == 0.0
