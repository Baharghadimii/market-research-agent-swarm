import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.evidence import (
    apply_evidence,
    pick_reddit_threads,
    preview_pasted,
    coverage_summary,
    evidence_stats,
    parse_pasted,
    clean_html,
    discourse_posts,
    person_key,
    quote_is_verbatim,
    strength_of,
    verify_extractions,
)

import pytest

import tools.evidence as evidence


def row(i, author="ann", platform="GitHub", status="open"):
    return {
        "id": i, "author": author, "platform": platform, "status": status,
        "quote": "the export keeps failing", "url": "https://x.test/1",
        "created": "2026-01-01", "kind": "complaint", "theme": "export",
        "text": "the export keeps failing on large files",
    }


def test_quote_must_really_appear():
    text = "I’ve tried   everything and the export keeps failing."
    assert quote_is_verbatim("I've tried everything and the EXPORT keeps failing", text)
    assert not quote_is_verbatim("the export always fails for everyone", text)
    assert not quote_is_verbatim("export", text)


def test_clean_html_removes_text_quoted_from_others():
    raw = "<blockquote>someone else's words</blockquote><p>my own &amp; words</p><pre>code</pre>"
    assert clean_html(raw) == "my own & words"


def test_verify_rejects_invented_quotes_and_sellers():
    store = {
        "E1": {"id": "E1", "text": "the export keeps failing on large files"},
        "E2": {"id": "E2", "text": "hire me, I fix export problems quickly and cheaply"},
        "E3": {"id": "E3", "text": "love this tool, it has been very good for our team"},
    }
    verified, counts = verify_extractions([
        {"item_id": "E1", "quote": "the export keeps failing", "kind": "complaint", "theme": "export"},
        {"item_id": "E1", "quote": "exports are totally unusable now", "kind": "complaint"},
        {"item_id": "E9", "quote": "the export keeps failing", "kind": "complaint"},
        {"item_id": "E2", "quote": "I fix export problems quickly", "kind": "complaint"},
        {"item_id": "E3", "quote": "very good for our team", "kind": "seller"},
    ], store)
    assert list(verified) == ["E1"]
    assert counts == {"extracted": 5, "rejected_unverified": 2, "filtered_sellers": 2}


def test_same_person_counts_once_and_unknowns_collapse():
    assert person_key({"author": " Ann ", "platform": "GitHub"}) == person_key({"author": "ann", "platform": "GitHub"})
    assert person_key({"author": "ann", "platform": "GitHub"}) != person_key({"author": "ann", "platform": "App Store"})
    assert person_key({"author": "", "platform": "X"}) == person_key({"author": "[deleted]", "platform": "X"})


def test_strength_needs_people_and_platforms():
    assert strength_of(40, 1) == "Narrow"
    assert strength_of(3, 2) == "Thin"
    assert strength_of(5, 2) == "Moderate"
    assert strength_of(15, 3) == "Strong"


def report_with(*ids_per_opportunity):
    return {
        "the_call": {"recommended_focus": "first idea"},
        "watch_list": [],
        "opportunities": [
            {"name": f"Opp {n}", "what": f"idea {n}", "who": "w", "timing": "t",
             "validation_plan": ["step"], "evidence_ids": ids}
            for n, ids in enumerate(ids_per_opportunity)
        ],
    }


def test_invented_ids_are_ignored_and_counts_come_from_code():
    verified = {"E1": row("E1"), "E2": row("E2", author="ann")}
    report = apply_evidence(report_with(["E1", "E2", "E99"]), verified)
    opp = report["opportunities"][0]
    assert opp["evidence_strength"]["people"] == 1
    assert opp["evidence_strength"]["mentions"] == 2
    assert report["evidence_notice"].startswith("Evidence is thin")


def test_unsupported_top_opportunity_cannot_stay_the_recommendation():
    verified = {"E1": row("E1")}
    report = apply_evidence(report_with([], ["E1"]), verified)
    assert [o["name"] for o in report["opportunities"]] == ["Opp 1"]
    assert report["the_call"]["recommended_focus"] == "idea 1"
    assert "Opp 0" in report["watch_list"][0]


def test_internal_ids_do_not_reach_readers():
    report = report_with(["E1"])
    report["watch_list"] = ["Too simple [E5], too advanced [E7, E8]."]
    report = apply_evidence(report, {"E1": row("E1")})
    assert report["watch_list"] == ["Too simple, too advanced."]


def test_no_evidence_means_no_recommendation():
    report = apply_evidence(report_with(["E5"]), {})
    assert report["opportunities"] == []
    assert report["the_call"]["recommended_focus"].startswith("Cannot make a call")


def test_forum_host_must_be_on_the_list():
    with pytest.raises(ValueError):
        discourse_posts("169.254.169.254", "anything")


def test_old_and_happy_app_reviews_are_dropped(monkeypatch):
    def review(rating, date):
        return {"im:rating": {"label": str(rating)}, "updated": {"label": date},
                "title": {"label": "t"}, "content": {"label": "body"},
                "author": {"name": {"label": "a"}}}

    recent = (evidence._cutoff() + evidence.timedelta(days=1)).strftime("%Y-%m-%d")
    feed = {"feed": {"entry": [review(1, recent), review(5, recent), review(1, "2020-01-01")]}}
    search = {"results": [{"trackId": 1, "trackName": "App", "trackViewUrl": "https://x.test"}]}
    monkeypatch.setattr(evidence, "_get", lambda url, *a, **k: search if "search" in url else feed)
    assert len(evidence.app_store_reviews("App", apps=1)) == 1


def test_pasted_text_splits_on_blank_lines_and_keeps_links():
    raw = (
        "This app charged me twice and support never replied.\nhttps://www.reddit.com/r/x/comments/1/a\n\n"
        "ok\n\n"
        "I gave up and made my own spreadsheet to track it all."
    )
    items, unused, mode = parse_pasted("reddit", raw)
    assert mode == "comments"
    assert len(items) == 2 and unused == 1
    assert items[0].url == "https://www.reddit.com/r/x/comments/1/a"
    assert "reddit.com" not in items[0].text
    assert items[1].url == ""
    assert items[0].platform == "Reddit (pasted by you)"
    assert items[0].author != items[1].author


def test_pasted_text_removes_contact_details_and_foreign_links():
    text = "Email me at jane.doe@example.com or call 604-555-0199 about this awful app https://evil.test/x"
    item = parse_pasted("facebook", text)[0][0]
    assert "jane.doe" not in item.text and "555" not in item.text
    assert item.url == ""


def test_pasted_alone_cannot_be_strong():
    rows = {}
    for n in range(10):
        rows[f"A{n}"] = row(f"A{n}", author=f"a{n}", platform="Reddit (pasted by you)")
        rows[f"B{n}"] = row(f"B{n}", author=f"b{n}", platform="Facebook (pasted by you)")
    rows["C"] = row("C", author="c", platform="GitHub")
    stats = evidence_stats(list(rows), rows)
    assert stats["level"] == "Moderate"
    assert stats["pasted"] == 20


def test_report_warns_about_pasted_evidence():
    rows = {"E1": row("E1", platform="Reddit (pasted by you)")}
    report = apply_evidence(report_with(["E1"]), rows)
    assert "could not be independently checked" in report["evidence_notice"]


def test_pasted_only_idea_cannot_outrank_checked_evidence():
    rows = {"E1": row("E1", platform="Reddit (pasted by you)"), "E2": row("E2", author="bo")}
    report = apply_evidence(report_with(["E1"], ["E2"]), rows)
    assert [o["name"] for o in report["opportunities"]] == ["Opp 1", "Opp 0"]
    assert report["the_call"]["recommended_focus"] == "idea 1"


def test_ranking_ignores_pasted_comments():
    rows = {
        "P1": row("P1", author="p1", platform="Reddit (pasted by you)"),
        "P2": row("P2", author="p2", platform="Reddit (pasted by you)"),
        "Y1": row("Y1", author="y1", platform="YouTube"),
    }
    rows.update({f"A{n}": row(f"A{n}", author=f"a{n}", platform="App Store") for n in range(5)})
    report = apply_evidence(report_with(["P1", "P2", "Y1"], [f"A{n}" for n in range(5)]), rows)
    assert [o["name"] for o in report["opportunities"]] == ["Opp 1", "Opp 0"]
    assert report["the_call"]["recommended_focus"] == "idea 1"


def test_spread_across_platforms_beats_volume_on_one():
    rows = {f"A{n}": row(f"A{n}", author=f"a{n}", platform="App Store") for n in range(12)}
    rows.update({f"G{n}": row(f"G{n}", author=f"g{n}", platform="GitHub") for n in range(3)})
    rows.update({f"H{n}": row(f"H{n}", author=f"h{n}", platform="Hacker News") for n in range(3)})
    one_platform = [f"A{n}" for n in range(12)]
    two_platforms = [f"G{n}" for n in range(3)] + [f"H{n}" for n in range(3)]
    report = apply_evidence(report_with(one_platform, two_platforms), rows)
    assert [o["evidence_strength"]["level"] for o in report["opportunities"]] == ["Moderate", "Narrow"]


def test_equal_evidence_keeps_the_synthesizer_order():
    rows = {"E1": row("E1", author="a"), "E2": row("E2", author="b")}
    report = apply_evidence(report_with(["E1"], ["E2"]), rows)
    assert [o["name"] for o in report["opportunities"]] == ["Opp 0", "Opp 1"]


def test_coverage_says_reddit_was_only_pasted():
    log = [{"type": "pasted", "target": "Reddit", "items": 3}]
    cov = coverage_summary(log, {}, {}, {})
    assert "Reddit (only the comments you pasted)" in cov["not_searched"]
    assert "Facebook (groups are private, no API)" in cov["not_searched"]
    assert "Facebook (only the comments you pasted)" in coverage_summary(
        [{"type": "pasted", "target": "Facebook", "items": 1}], {}, {}, {}
    )["not_searched"]
    assert "not against the original site" in cov["limits"]


REDDIT_PAGE = """Skip to main content
Open menu
Reddit
Log In
r/speechdelays
•
2 mo. ago
tired_mom_22
Waitlist for speech therapy is over a year, what do you all do in the meantime?
Our pediatrician referred us in March and the earliest slot is next spring. The apps we tried are all flashcards.
Upvote
48
Downvote
31
Go to comments
Share
Sort by:
Best
Search Comments
dadofthree
•
2mo ago
We used the library's free early literacy sessions while we waited, more useful than any paid app.
Upvote
12
Downvote
Reply
Award
Share
tired_mom_22
OP
•
2mo ago
Thank you, I did not know libraries did that, checking ours this week.
Upvote
3
Downvote
Reply
Share
slp_in_training
•
1mo ago
Ask the clinic for a home program sheet. Most will give one even before your first appointment.
Reply
Share
5 more replies
"""

FACEBOOK_PAGE = """Speech Delay Parents Support Group
Jane Doe
Admin
3d
Does anyone else feel like the apps are designed to upsell you while your kid is playing? Every two minutes a popup.
Like
Comment
Share
12
Most relevant
Maria Lopez
Yes! We deleted two apps because of this, my son kept tapping the buy button.
2d
Like
Reply
4
Sam Patel
Top fan
We moved to printed picture cards from our therapist, cheaper and no popups at all.
1d
Like
Reply
View more comments
"""


def test_whole_reddit_page_becomes_comments_with_authors():
    items, unused, mode = parse_pasted("reddit", "https://www.reddit.com/r/speechdelays/comments/abc123/x\n" + REDDIT_PAGE)
    texts = [i.text for i in items]
    assert mode == "page"
    assert texts[0].startswith("Waitlist for speech therapy")
    assert any(t.startswith("We used the library") for t in texts)
    assert any(t.startswith("Ask the clinic") for t in texts)
    assert not any(w in " ".join(texts) for w in ("Upvote", "Downvote", "Reply", "Skip to main", "more replies"))
    authors = {i.author for i in items if "library" in i.text or "Waitlist" in i.text or "Thank you" in i.text}
    assert authors == {"pasted-reddit-tired_mom_22", "pasted-reddit-dadofthree"}
    assert all(i.url == "https://www.reddit.com/r/speechdelays/comments/abc123/x" for i in items)


def test_same_reddit_author_counts_once():
    preview = preview_pasted("reddit", REDDIT_PAGE)
    assert preview["mode"] == "page"
    assert preview["people"] == preview["comments"] - 1


def test_whole_facebook_page_drops_names_from_text():
    items, _, mode = parse_pasted("facebook", FACEBOOK_PAGE)
    assert mode == "page"
    joined = " ".join(i.text for i in items)
    for name in ("Jane Doe", "Maria Lopez", "Sam Patel", "Top fan", "Admin"):
        assert name not in joined
    assert {i.author for i in items} >= {"pasted-facebook-maria lopez", "pasted-facebook-sam patel"}
    assert any(i.text.startswith("Does anyone else feel") for i in items)


def test_reddit_threads_are_picked_from_search_results():
    results = [
        {"title": "Waitlist help : r/speechdelays", "link": "https://www.reddit.com/r/speechdelays/comments/abc123/waitlist_help/"},
        {"title": "Same thread again", "link": "https://www.reddit.com/r/speechdelays/comments/abc123/waitlist_help/?sort=new"},
        {"title": "A subreddit page", "link": "https://www.reddit.com/r/speechdelays/"},
        {"title": "Not reddit", "link": "https://example.com/r/x/comments/1"},
    ]
    threads = pick_reddit_threads(results)
    assert threads == [{"title": "Waitlist help", "subreddit": "r/speechdelays",
                        "url": "https://www.reddit.com/r/speechdelays/comments/abc123", "date": ""}]


def test_app_match_needs_the_same_website(monkeypatch):
    apps = {"results": [
        {"trackName": "Otter Transcribe Voice Notes", "sellerUrl": "https://otter.ai", "userRatingCount": 90000,
         "averageUserRating": 4.7, "formattedPrice": "Free", "trackViewUrl": "https://apps.apple.com/app/1"},
        {"trackName": "Otter - Restaurant Manager", "sellerUrl": "https://www.tryotter.com/", "userRatingCount": 1200,
         "averageUserRating": 4.5, "formattedPrice": "Free", "trackViewUrl": "https://apps.apple.com/app/2"},
    ]}
    monkeypatch.setattr(evidence, "_get", lambda *a, **k: apps)
    found = evidence.app_store_strength("Otter", "https://www.tryotter.com/delivery")
    assert found["app_ratings"] == 1200 and found["strength"] == "Small"
    assert evidence.app_store_strength("Otter", "https://unrelated.example/otter") is None
    assert evidence.app_store_strength("Otter") is None  # no website and no exact name: don't guess



def test_offers_to_do_the_work_are_sellers():
    for text in (
        "I also fix and finish apps built with Lovable, Bolt, Cursor or Replit (auth, Supabase RLS, deploy issues)",
        "Location: Dubai. Remote: Yes. Willing to relocate: No. Technologies: Next.js",
        "We help founders take their ideas built on lovable from scaffolding to production",
        "helping founders take their ideas built on platforms like v0.dev to production",
    ):
        assert evidence.is_promotional(text), text
    for text in (
        "I built an app with Lovable and now Stripe keeps failing for my customers",
        "I fixed it myself after three days but I would have paid someone to do it",
    ):
        assert not evidence.is_promotional(text), text


def test_hn_hiring_threads_are_skipped(monkeypatch):
    hits = {"hits": [
        {"objectID": "1", "author": "a", "comment_text": "SEEKING WORK, I fix apps", "story_title": "Ask HN: Who wants to be hired? (November 2026)"},
        {"objectID": "2", "author": "b", "comment_text": "Deploying my app broke twice", "story_title": "Show HN: My deploy tool"},
    ]}
    monkeypatch.setattr(evidence, "_get", lambda *a, **k: hits)
    assert [i.author for i in evidence.hn_comments("deploy")] == ["b"]



def test_a_deliberate_no_is_reported_as_a_finding():
    report = {"the_call": {"recommended_focus": "Don't build this: banks block it."},
              "opportunities": [], "watch_list": ["CSV import tool"]}
    out = apply_evidence(report, {"E1": row("E1")})
    assert out["the_call"]["recommended_focus"] == "Don't build this: banks block it."
    assert "found no opportunity worth recommending" in out["evidence_notice"]
    assert out["watch_list"] == ["CSV import tool"]



def test_preview_says_how_many_comments_were_left_out(monkeypatch):
    monkeypatch.setattr(evidence, "MAX_PASTED_PER_SOURCE", 3)
    raw = "\n\n".join(f"Comment number {n} about a real budgeting problem here" for n in range(5))
    monkeypatch.setattr(evidence.parse_pasted, "__defaults__", (3, evidence.MAX_PASTED_CHARS))
    p = evidence.preview_pasted("reddit", raw)
    assert p["comments"] == 3 and p["left_out"] == 2 and p["capped"] is True
    small = evidence.preview_pasted("reddit", "Just one comment about a real budgeting problem")
    assert small["left_out"] == 0 and small["capped"] is False



def test_effort_counts_as_a_buyer_signal():
    store = {
        "E1": {"id": "E1", "text": "I keep a spreadsheet every month because no app works for this", "author": "a",
               "platform": "App Store", "status": "unknown", "url": "https://x.test/1", "created": ""},
        "E2": {"id": "E2", "text": "Tried four different apps and gave up on all of them last year", "author": "b",
               "platform": "App Store", "status": "unknown", "url": "https://x.test/2", "created": ""},
        "E3": {"id": "E3", "text": "This bug is annoying but not a big deal for me personally", "author": "c",
               "platform": "App Store", "status": "unknown", "url": "https://x.test/3", "created": ""},
    }
    verified, _ = verify_extractions([
        {"item_id": "E1", "quote": "I keep a spreadsheet every month", "kind": "workaround", "signal": "workaround"},
        {"item_id": "E2", "quote": "Tried four different apps and gave up", "kind": "complaint", "signal": "tried_products"},
        {"item_id": "E3", "quote": "This bug is annoying but not a big deal", "kind": "complaint", "signal": "bogus"},
    ], store)
    assert [verified[i]["signal"] for i in ("E1", "E2", "E3")] == ["workaround", "tried_products", "none"]
    report = apply_evidence(report_with(["E1", "E2", "E3"]), verified)
    bs = report["opportunities"][0]["buyer_signals"]
    assert bs["people"] == 2 and bs["kinds"] == {"tried_products": 1, "workaround": 1}
    assert report["opportunities"][0]["pay_signals"]["people"] == 0  # effort is not the same as paying


def test_old_pay_field_still_counts():
    store = {"E1": {"id": "E1", "text": "I pay twenty dollars a month and it still breaks", "author": "a",
                    "platform": "App Store", "status": "unknown", "url": "https://x.test/1", "created": ""}}
    verified, _ = verify_extractions([{"item_id": "E1", "quote": "I pay twenty dollars a month", "kind": "complaint",
                                       "pay": "pays_now"}], store)
    assert verified["E1"]["signal"] == "pays_now" and verified["E1"]["pay"] == "pays_now"



def test_workaround_quotes_count_as_buyer_signals():
    assert evidence._signal_of({"kind": "workaround"}) == "workaround"
    assert evidence._signal_of({"kind": "workaround", "signal": "time_cost"}) == "time_cost"
    assert evidence._signal_of({"kind": "complaint"}) == "none"


SHOPIFY_PAGE = """
<div data-merchant-review="" data-review-content-id="11" class="x">
  <div aria-label="1 out of 5 stars" role="img"></div>
  <div class="tw-text-body-xs">  November 12, 2026  </div>
  <div data-truncate-content-copy class="m"><p class="tw-break-words">Charged me twice &amp; support never replied.</p></div>
  <span class="tw-overflow-hidden tw-text-ellipsis tw-whitespace-nowrap" title="Olive &amp; Co">Olive</span>
  <div data-merchant-review-reply><div data-truncate-content-copy><p>Sorry to hear that! Please contact us.</p></div></div>
</div>
<div data-merchant-review="" data-review-content-id="12" class="x">
  <div aria-label="2 out of 5 stars" role="img"></div>
  <div>Edited October 3, 2026</div>
  <div data-truncate-content-copy class="m"><p class="tw-break-words"></p></div>
  <span class="tw-overflow-hidden tw-text-ellipsis" title="Quiet Shop">Quiet</span>
</div>
<div data-merchant-review="" data-review-content-id="13" class="x">
  <div aria-label="1 out of 5 stars" role="img"></div>
  <div>January 2, 2020</div>
  <div data-truncate-content-copy><p>Old complaint.</p></div>
  <span class="tw-text-ellipsis" title="Old Shop">Old</span>
</div>
"""


def test_shopify_reviews_are_parsed_without_the_developer_reply():
    rows = evidence.parse_shopify_reviews(SHOPIFY_PAGE)
    assert [r["id"] for r in rows] == ["11", "12", "13"]
    assert rows[0] == {"id": "11", "rating": 1, "created": "2026-11-12", "shop": "Olive & Co",
                       "text": "Charged me twice & support never replied."}
    assert rows[1]["created"] == "2026-10-03" and rows[1]["text"] == ""


def test_shopify_connector_drops_empty_and_old_reviews(monkeypatch):
    class Resp:
        status_code, text = 200, SHOPIFY_PAGE
        def raise_for_status(self): pass
    calls = []
    monkeypatch.setattr(evidence, "_find_shopify_apps", lambda q, n: ["judgeme"])
    monkeypatch.setattr(evidence.requests, "get", lambda url, **k: calls.append(url) or Resp())
    items = evidence.shopify_app_reviews("reviews", pages=2)
    assert [i.author for i in items] == ["Olive & Co"]
    assert items[0].platform == "Shopify App Store"
    assert items[0].url == "https://apps.shopify.com/judgeme/reviews#review-11"
    assert len(calls) == 1  # fewer than 10 reviews means there is no next page
    assert "sort_by=newest" in calls[0] and "q=" not in calls[0]


def test_shopify_search_page_is_never_used(monkeypatch):
    monkeypatch.setenv("SERPER_API_KEY", "x")
    import tools.search
    monkeypatch.setattr(tools.search, "serper_results", lambda q: [
        {"link": "https://apps.shopify.com/search?q=reviews"},
        {"link": "https://apps.shopify.com/categories/marketing"},
        {"link": "https://apps.shopify.com/judgeme/reviews?page=3"},
        {"link": "https://apps.shopify.com/judgeme"},
        {"link": "https://apps.shopify.com/loox"},
    ])
    assert evidence._find_shopify_apps("reviews", 3) == ["judgeme", "loox"]
