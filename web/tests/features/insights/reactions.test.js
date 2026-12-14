import { describe, expect, it } from "vitest";

import { generateInsights } from "../../../src/features/analytics/insights.js";
import { buildInsightReaction } from "../../../src/features/insights/reactions.js";

const POSED_IDS = [
    ["early-bird", "#pip-pose-stretch"],
    ["night-owl", "#pip-pose-coffee"],
    ["steady-pace", "#pip-pose-thumbs-up"],
    ["trending-up", "#pip-pose-flex"],
    ["slowing", "#pip-pose-breather"],
    ["topic-shift", "#pip-pose-point"],
    ["engagement-shift", "#pip-pose-discuss"],
    ["quiet-stretch", "#pip-pose-doze"],
    ["super-engager", "#pip-pose-high-five"],
    ["topic-master", "#pip-pose-trophy"],
    ["streak", "#pip-pose-fist-pump"],
    ["weekday", "#pip-pose-thumbs-up"],
];

describe("buildInsightReaction", () => {
    it("stamps a decorative, inert Pip that reuses the shared wobble filter", () => {
        const markup = buildInsightReaction("trending-up");

        expect(markup).toContain('class="insight-reaction"');
        expect(markup).toContain('aria-hidden="true"');
        expect(markup).toContain('focusable="false"');
        expect(markup).toContain('filter="url(#pipWobble)"');
    });

    it("bobs and blinks on the shared loops rather than loops of its own", () => {
        const markup = buildInsightReaction("trending-up");

        // The slower pace is a scoped duration override in features/insights.css.
        // The classes are the shared ones.
        expect(markup).toContain('class="pip-bob"');
        expect(markup).toContain('class="pip-blink"');
    });

    /* steady-pace and weekday share the thumbs-up pose. This test checks that each
       id gets its assigned pose, not that all twelve poses differ. */
    it.each(POSED_IDS)("gives %s the pose it was assigned", (id, marker) => {
        expect(buildInsightReaction(id)).toContain(marker);
    });

    it("covers every insight id the analytics rules can generate", () => {
        // Input that makes the rules emit every id at once: a peak hour of 03:00
        // for the early bird, a rising trend, a topic shift, a ratio shift, a
        // light period, a comment-heavy ratio, topics, and a streak.
        const view = {
            totals: { total: 8, posts: 1, comments: 30 },
            peakHour: { hour: 3 },
            peakDay: { dayIndex: 2 },
            trend: { direction: "up", percent: 42 },
            topicShift: { from: "hiring", to: "design" },
            ratioTrend: { direction: "more-engaging" },
            topics: [{ topic: "design", count: 12 }],
            streaks: { current: 120 },
        };
        const generated = generateInsights(view).insights.map((insight) => insight.id);
        // These ids cannot fire together with the input above. The peak hour
        // yields one of early-bird, night-owl, or steady-pace, and the trend
        // runs in one direction.
        const alternatives = ["night-owl", "steady-pace", "slowing"];
        const posed = POSED_IDS.map(([id]) => id);

        expect(new Set([...generated, ...alternatives])).toEqual(new Set(posed));
    });

    it.each([["unknown-insight"], [""], [undefined], [null], ["constructor"], ["toString"]])(
        "falls back to the neutral pose for %s",
        (id) => {
            const markup = buildInsightReaction(id);

            expect(markup).toBe(buildInsightReaction("no-such-insight"));
            // The neutral reading pose.
            expect(markup).toContain("#pip-pose-read");
        },
    );

    it("stands every pose upright except the doze, which leans on the card edge", () => {
        expect(buildInsightReaction("quiet-stretch")).toContain('transform="rotate(8 70 96)"');
        expect(buildInsightReaction("weekday")).toContain('transform="rotate(0 70 96)"');
    });

    it.each([
        ["quiet-stretch", "doze"],
        ["early-bird", "stretch"],
    ])("draws %s (%s) with closed eyes and no blink layer", (id) => {
        expect(buildInsightReaction(id)).not.toContain('class="pip-blink"');
    });

    it("adds the blink layer to poses with open eyes", () => {
        expect(buildInsightReaction("steady-pace")).toContain('class="pip-blink"');
        expect(buildInsightReaction("no-such-insight")).toContain('class="pip-blink"');
    });

    it("renders as a single element that parses into real SVG", () => {
        const host = document.createElement("div");
        host.innerHTML = buildInsightReaction("topic-master");

        expect(host.childElementCount).toBe(1);
        expect(host.firstElementChild.tagName.toLowerCase()).toBe("svg");
        expect(host.firstElementChild.getAttribute("viewBox")).toBe("13 0 126 126");
    });
});
