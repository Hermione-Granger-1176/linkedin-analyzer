import { PIP_BLINK } from "../../shared/ui/pip-parts.js";

/* Tutorial Pip. The svg's data-pose is present or wave, and CSS shows the
   point or welcome pose to match. */
const MASCOT_MARKUP = `
<svg
    class="tutorial-mascot"
    data-pose="present"
    data-facing="right"
    viewBox="38 4 92 152"
    aria-hidden="true"
    focusable="false"
>
    <g filter="url(#pipWobble)">
        <g class="tutorial-mascot-arm" data-pose="present">
            <use href="#pip-pose-point" />
        </g>
        <g class="tutorial-mascot-arm" data-pose="wave">
            <use href="#pip-pose-welcome" />
        </g>
        ${PIP_BLINK}
    </g>
</svg>
`;

/**
 * Build the decorative tutorial mascot.
 * @returns {SVGSVGElement}
 */
export function buildTutorialMascot() {
    const holder = document.createElement("div");
    holder.innerHTML = MASCOT_MARKUP.trim();
    return /** @type {SVGSVGElement} */ (/** @type {unknown} */ (holder.firstElementChild));
}

/**
 * Pick the pose for the step being shown.
 * @param {SVGSVGElement | null} mascot - Mascot element
 * @param {boolean} isLastStep - Whether the tour ends on this step
 */
export function setTutorialMascotPose(mascot, isLastStep) {
    if (!mascot) {
        return;
    }
    mascot.dataset.pose = isLastStep ? "wave" : "present";
}

/**
 * Turn Pip toward the highlighted target, matching the arrow direction.
 * @param {SVGSVGElement | null} mascot - Mascot element
 * @param {boolean} facesLeft - Whether the target sits left of the card
 */
export function setTutorialMascotFacing(mascot, facesLeft) {
    if (!mascot) {
        return;
    }
    mascot.dataset.facing = facesLeft ? "left" : "right";
}
