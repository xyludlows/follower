import csv
import json
from pathlib import Path


def test_build_candidate_rows_preserves_exa_and_ultra_sources():
    from scripts.generate_five_topic_ranked_html import build_candidate_rows

    data = {
        "exa": {
            "煤炭": [
                {
                    "title": "Coal supply update",
                    "url": "https://example.com/coal",
                    "domain": "example.com",
                    "published": "2026-06-14",
                    "content": "China coking coal supply remains tight.",
                }
            ]
        },
        "ultra": {
            "煤炭": [
                {
                    "published": "2026-06-11",
                    "source": "meeting",
                    "title": "煤炭会议",
                    "content": "焦煤供给收缩，动力煤进入迎峰度夏。",
                }
            ]
        },
    }

    rows = build_candidate_rows(data, topics=["煤炭"], per_topic_exa=1, per_topic_ultra=1)

    assert [row["source_type"] for row in rows] == ["exa_search", "ultramarinus_txt_short"]
    assert rows[0]["watch_name"] == "煤炭"
    assert rows[0]["source_url"] == "https://example.com/coal"
    assert rows[1]["source_title"] == "煤炭会议"
    assert rows[0]["content_hash"]


def test_render_ranked_html_keeps_original_decision_fields(tmp_path):
    from scripts.generate_five_topic_ranked_html import render_ranked_html

    rank_rows = [
        {
            "watch_name": "煤炭",
            "source_type": "exa_search",
            "source_url": "https://example.com/coal",
            "source_title": "Coal supply update",
            "source_domain": "example.com",
            "topic_id": "exa_001",
            "published_at": "2026-06-14",
            "priority": "P1",
            "direction": "positive",
            "evidence_strength": "medium",
            "confidence": "0.72",
            "previous_view": "此前认知是焦煤受安监约束。",
            "new_info": "新增信息是海外公开源确认供给仍偏紧。",
            "delta": "边际变化是供给紧张持续时间可能更长。",
            "impact_variables": "焦煤价格; 安监",
            "transmission_chain": "供给约束 -> 焦煤价格 -> 煤炭股盈利预期",
            "suggested_action": "纳入P1跟踪。",
            "filter_reason": "",
        }
    ]
    candidate_rows = [
        {
            "watch_name": "煤炭",
            "source_type": "exa_search",
            "source_url": "https://example.com/coal",
            "source_title": "Coal supply update",
            "source_domain": "example.com",
            "topic_id": "exa_001",
            "first_line": "China coking coal supply remains tight.",
            "content": "Full source text.",
            "match_type": "exa",
            "score": "95",
        }
    ]

    html = render_ranked_html(rank_rows, candidate_rows)

    assert "DER Daily Edge Radar" in html
    assert "新增信息" in html
    assert "边际变化" in html
    assert "新增信息是海外公开源确认供给仍偏紧" in html
    assert "边际变化是供给紧张持续时间可能更长" in html


def test_render_grouped_ranked_html_groups_entries_by_watch_name():
    from scripts.generate_five_topic_ranked_html import render_grouped_ranked_html

    rank_rows = [
        {
            "watch_name": "煤炭",
            "source_type": "exa_search",
            "source_url": "https://example.com/coal-a",
            "source_title": "Coal A",
            "source_domain": "example.com",
            "topic_id": "exa_001",
            "published_at": "2026-06-14",
            "priority": "P0",
            "direction": "positive",
            "evidence_strength": "strong",
            "confidence": "0.86",
            "previous_view": "此前认知A",
            "new_info": "新增信息A",
            "delta": "边际变化A",
            "impact_variables": "焦煤价格",
            "transmission_chain": "供给 -> 价格",
            "suggested_action": "动作A",
            "filter_reason": "",
        },
        {
            "watch_name": "煤炭",
            "source_type": "exa_search",
            "source_url": "https://example.com/coal-b",
            "source_title": "Coal B",
            "source_domain": "example.com",
            "topic_id": "exa_002",
            "published_at": "2026-06-14",
            "priority": "P1",
            "direction": "verify",
            "evidence_strength": "medium",
            "confidence": "0.66",
            "previous_view": "此前认知B",
            "new_info": "新增信息B",
            "delta": "边际变化B",
            "impact_variables": "动力煤需求",
            "transmission_chain": "需求 -> 价格",
            "suggested_action": "动作B",
            "filter_reason": "",
        },
    ]
    candidate_rows = [
        {
            "watch_name": "煤炭",
            "source_type": "exa_search",
            "source_url": "https://example.com/coal-a",
            "source_title": "Coal A",
            "source_domain": "example.com",
            "topic_id": "exa_001",
            "first_line": "first A",
            "content": "source A",
            "match_type": "exa",
            "score": "99",
        },
        {
            "watch_name": "煤炭",
            "source_type": "exa_search",
            "source_url": "https://example.com/coal-b",
            "source_title": "Coal B",
            "source_domain": "example.com",
            "topic_id": "exa_002",
            "first_line": "first B",
            "content": "source B",
            "match_type": "exa",
            "score": "98",
        },
    ]

    html = render_grouped_ranked_html(rank_rows, candidate_rows, topic_order=["煤炭"])

    assert html.count('class="topic-group"') == 1
    assert "煤炭" in html
    assert "Total 2" in html
    assert "P0 1" in html
    assert "P1 1" in html
    assert "新增信息A" in html
    assert "边际变化B" in html
