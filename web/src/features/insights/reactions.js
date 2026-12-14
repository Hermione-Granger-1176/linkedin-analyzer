import { PIP_BLINK } from "../../shared/ui/pip-parts.js";

/** @type {Map<unknown, string>} */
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
 * Only known artwork names are interpolated into the SVG.
 * @param {unknown} insightId - Identifier from the analytics rules.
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
