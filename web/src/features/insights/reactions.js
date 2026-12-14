import { PIP_BLINK } from "../../shared/ui/pip-parts.js";

/**
 * Pose names keyed by the insight ids in features/analytics/insights.js. A Map
 * lookup misses keys such as "constructor", so they get the read pose.
 * @type {Map<unknown, string>}
 */
const POSES = new Map([
    ["early-bird", "stretch"],
    ["night-owl", "coffee"],
    ["steady-pace", "thumbs-up"],
    ["trending-up", "flex"],
    ["slowing", "breather"],
    ["topic-shift", "point"],
    ["engagement-shift", "discuss"],
    ["quiet-stretch", "doze"],
    ["super-engager", "high-five"],
    ["topic-master", "trophy"],
    ["streak", "fist-pump"],
    ["weekday", "thumbs-up"],
]);

/**
 * Build the decorative Pip for an insight card. Unknown ids get the read pose.
 * Only pose names from POSES reach the markup. The doze pose leans right. The
 * doze and stretch poses have closed eyes and get no blink layer.
 * @param {unknown} insightId - The insight's id from the analytics rules.
 * @returns {string} Decorative SVG for the corner of an insight card.
 */
export function buildInsightReaction(insightId) {
    const pose = POSES.get(insightId) ?? "read";
    const lean = pose === "doze" ? 8 : 0;
    const eyes = pose === "doze" || pose === "stretch" ? "" : PIP_BLINK;
    return `<svg class="insight-reaction" viewBox="13 0 126 126" aria-hidden="true" focusable="false">
        <g filter="url(#pipWobble)">
            <g transform="rotate(${lean} 70 96)">
                <g class="pip-bob"><use href="#pip-pose-${pose}" />${eyes}</g>
            </g>
        </g>
    </svg>`;
}
