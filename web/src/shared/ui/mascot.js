/* Pip mascot interactions: click splats, the clean-export cheer, the PDF staple,
   and the upload eraser. These animations are decorative and disabled when
   reduced motion is requested. */

import { DataCache } from "../../platform/persistence/data-cache.js";
import { DomEvents } from "../dom-events.js";

import { playOneShot, prefersReducedMotion } from "./motion.js";

const SPLAT_TARGETS = ".primary-btn, .download-btn";
const SPLAT_PATH =
    "M13 1 q5 5 6 10 q4 1 4 4 q-1 3 -5 2 q-2 5 -6 6 q-5 0 -7 -5 q-4 1 -4 -3 q0 -3 4 -4 q0 -6 8 -10 Z";
/* Remove the splat after its 0.55s CSS animation. */
const SPLAT_LIFETIME_MS = 800;
/* The event upload.js broadcasts once a wipe has actually gone through. */
const STORAGE_CLEARED = "storageCleared";

/* One-shot pose configuration. Keep the durations slightly beyond the 1.4s
   pip-moment-in animation in components/mascot.css. */
const CHEER = Object.freeze({ id: "cleanCheer", activeClass: "is-cheering", durationMs: 1700 });
const STAPLE = Object.freeze({ id: "pdfStaple", activeClass: "is-stapling", durationMs: 1700 });
const ERASER = Object.freeze({ id: "clearEraser", activeClass: "is-erasing", durationMs: 1700 });

/** @type {Map<string, number>} */
const momentTimers = new Map();
let initialized = false;

/**
 * Drop a short-lived ink splat inside a clicked button, where the pointer was.
 * @param {MouseEvent} event - The click that landed on the button.
 * @param {Element} button - The button the splat belongs to.
 * @returns {void}
 */
function spawnSplat(event, button) {
    const rect = button.getBoundingClientRect();
    const splat = document.createElement("span");
    splat.className = "pip-splat";
    splat.setAttribute("aria-hidden", "true");
    splat.innerHTML = `<svg viewBox="0 0 26 26"><path d="${SPLAT_PATH}"></path></svg>`;
    // Keyboard clicks (detail 0) report coordinates 0,0, so the splat is centered.
    const fromKeyboard = event.detail === 0;
    const x = fromKeyboard ? rect.width / 2 : event.clientX - rect.left;
    const y = fromKeyboard ? rect.height / 2 : event.clientY - rect.top;
    splat.style.left = `${x}px`;
    splat.style.top = `${y}px`;
    // Hidden screens do not emit animationend. The timeout removes the splat
    // even after navigation. A completed animation cancels that timeout.
    const backstop = window.setTimeout(() => splat.remove(), SPLAT_LIFETIME_MS);
    splat.addEventListener(
        "animationend",
        () => {
            window.clearTimeout(backstop);
            splat.remove();
        },
        { once: true },
    );
    button.appendChild(splat);
}

/**
 * Handle a delegated click and splat when it landed on a splattable button.
 * @param {MouseEvent} event - The document-level click event.
 * @returns {void}
 */
function handleClick(event) {
    if (prefersReducedMotion()) {
        return;
    }
    const button = DomEvents.closest(event, SPLAT_TARGETS);
    if (!button) {
        return;
    }
    spawnSplat(event, button);
}

/**
 * Show one of the moments, from its class, for as long as it is worth showing.
 * @param {{id: string, activeClass: string, durationMs: number}} moment - The pose to play.
 * @returns {void}
 */
function playMoment(moment) {
    if (prefersReducedMotion()) {
        return;
    }
    const { id, activeClass, durationMs } = moment;
    const pose = document.getElementById(id);
    if (!pose) {
        return;
    }

    momentTimers.set(
        id,
        playOneShot({
            element: pose,
            durationMs,
            previousTimer: momentTimers.get(id),
            apply: () => pose.classList.add(activeClass),
            reset: () => pose.classList.remove(activeClass),
            // Forgets the timer ID once it fires.
            done: () => momentTimers.delete(id),
        }),
    );
}

/**
 * Show the workbook after Excel downloads and the cheer after CSV downloads.
 * @param {"xlsx" | "csv"} format - Completed download format.
 * @returns {void}
 */
export function celebrateDownload(format = "csv") {
    const artwork = document.querySelector("#cleanCheer use");
    artwork?.setAttribute("href", format === "xlsx" ? "#pip-pose-workbook" : "#pip-pose-clean");
    playMoment(CHEER);
}

/**
 * Show the completed report under the export button, then put Pip away.
 * Called when a PDF has actually been built and downloaded.
 * @returns {void}
 */
export function celebrateStaple() {
    playMoment(STAPLE);
}

/**
 * Rub the Files card clean, then put Pip away. Driven by the storage-cleared
 * event, not by the button, so the sweep follows only a completed wipe. A failed
 * clear shows its own message in the card.
 * @returns {void}
 */
function celebrateClear() {
    playMoment(ERASER);
}

/**
 * Bind the mascot's event-driven decoration for the life of the page. Binding
 * is one-shot; later calls do nothing.
 * @returns {void}
 */
export function initMascot() {
    if (initialized) {
        return;
    }
    initialized = true;
    document.addEventListener("click", handleClick);
    // Start the eraser animation after storage announces a completed clear.
    // The notifier catches listener errors.
    DataCache.subscribe((/** @type {{type?: unknown}} */ event) => {
        if (event.type === STORAGE_CLEARED) {
            celebrateClear();
        }
    });
}
