import { sentryVitePlugin } from "@sentry/vite-plugin";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";

const sentryUploadEnabled = Boolean(
    process.env.SENTRY_AUTH_TOKEN && process.env.SENTRY_ORG && process.env.SENTRY_PROJECT,
);
const sentryReleaseName = process.env.VITE_APP_RELEASE;

export default defineConfig({
    base: "./",
    root: "web",
    publicDir: "public",
    build: {
        outDir: "dist",
        emptyOutDir: true,
        target: "es2022",
        sourcemap: sentryUploadEnabled ? "hidden" : false,
        rolldownOptions: {
            output: {
                // Svelte runtime modules are emitted as one shared chunk.
                codeSplitting: {
                    groups: [{ name: "svelte", test: /node_modules[\\/]svelte[\\/]/ }],
                },
            },
        },
    },
    worker: {
        // Module workers keep write-excel-file in its own chunk, loaded only for an Excel download.
        format: "es",
    },
    plugins: [
        svelte(),
        VitePWA({
            strategies: "injectManifest",
            srcDir: "src",
            filename: "sw.js",
            injectRegister: false,
            injectManifest: {
                globPatterns: ["**/*.{js,css,html,ico,png,svg,webmanifest,woff2}"],
            },
            integration: {
                configureCustomSWViteBuild: (inlineConfig) => {
                    const output = inlineConfig.build?.rollupOptions?.output;
                    if (!output) {
                        return;
                    }
                    // Removes inlineDynamicImports, which the PWA plugin sets, and sets
                    // codeSplitting to false.
                    const outputs = Array.isArray(output) ? output : [output];
                    for (const outputOptions of outputs) {
                        delete outputOptions.inlineDynamicImports;
                        outputOptions.codeSplitting = false;
                    }
                },
            },
            manifest: {
                name: "LinkedIn Analyzer",
                short_name: "LI Analyzer",
                description:
                    "Clean and analyze your LinkedIn data exports. Free, private, runs entirely in your browser.",
                start_url: "./",
                scope: "./",
                display: "standalone",
                background_color: "rgba(255, 253, 247, 1)",
                theme_color: "rgba(255, 253, 247, 1)",
                icons: [
                    {
                        src: "assets/icon-192.png",
                        sizes: "192x192",
                        type: "image/png",
                    },
                    {
                        src: "assets/icon-512.png",
                        sizes: "512x512",
                        type: "image/png",
                    },
                    {
                        src: "assets/icon.svg",
                        sizes: "any",
                        type: "image/svg+xml",
                    },
                ],
            },
        }),
        ...(sentryUploadEnabled
            ? [
                  sentryVitePlugin({
                      org: process.env.SENTRY_ORG,
                      project: process.env.SENTRY_PROJECT,
                      authToken: process.env.SENTRY_AUTH_TOKEN,
                      telemetry: false,
                      ...(sentryReleaseName ? { release: { name: sentryReleaseName } } : {}),
                      sourcemaps: {
                          filesToDeleteAfterUpload: ["web/dist/**/*.map"],
                      },
                  }),
              ]
            : []),
    ],
});
