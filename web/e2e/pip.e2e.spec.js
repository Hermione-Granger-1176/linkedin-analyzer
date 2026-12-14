const { expect, test } = require("@playwright/test");

test("every Pip use reference resolves and every pose draws at full size", async ({ page }) => {
    await page.goto("/");
    const drawings = page.locator('.pip-defs [id^="pip-pose-"]');
    await expect(drawings).toHaveCount(24);

    const broken = await page.evaluate(() => {
        const missing = Array.from(document.querySelectorAll('use[href^="#pip-"]'))
            .map((node) => node.getAttribute("href"))
            .filter((href) => href && !document.querySelector(href));
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        document.body.append(svg);
        for (const pose of document.querySelectorAll('.pip-defs [id^="pip-pose-"]')) {
            const instance = document.createElementNS(svg.namespaceURI, "use");
            instance.setAttribute("href", `#${pose.id}`);
            svg.append(instance);
            const bounds = svg.getBBox();
            if (bounds.height < 130 || bounds.width < 50) {
                missing.push(pose.id);
            }
            instance.remove();
        }
        svg.remove();
        return missing;
    });
    expect(broken).toEqual([]);
});
