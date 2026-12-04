import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

const SOURCE = await readFile(new URL("../../views/start_guard.js", import.meta.url), "utf8");

/* A page that has just run the guard: a document that keeps what is put on it, a timer that runs only when told. */
function openPage() {
    const listeners = {};
    const timers = new Map();
    let nextTimer = 1;
    let reloads = 0;

    function node(tag) {
        const children = [];
        const events = {};
        return {
            tagName: tag.toUpperCase(),
            style: {},
            children,
            textContent: "",
            attributes: {},
            setAttribute(name, value) {
                this.attributes[name] = value;
            },
            append(...added) {
                children.push(...added);
            },
            addEventListener(name, handler) {
                events[name] = handler;
            },
            click() {
                events.click();
            },
            remove() {
                this.removed = true;
            },
        };
    }

    const body = node("body");
    const document = {
        documentElement: {},
        body,
        createElement: node,
        addEventListener(name, handler, capture) {
            listeners[name] = { handler, capture };
        },
    };
    const window = {
        location: {
            reload() {
                reloads += 1;
            },
        },
        setTimeout(handler, delay) {
            timers.set(nextTimer, { handler, delay });
            return nextTimer++;
        },
        clearTimeout(id) {
            timers.delete(id);
        },
    };
    new Function("window", "document", SOURCE)(window, document);
    return {
        window,
        body,
        timers,
        reloads: () => reloads,
        fail: (tag) => listeners.error.handler({ target: { tagName: tag } }),
        captures: () => listeners.error.capture,
        message: () => body.children[0],
        delays: () => [...timers.values()].map((timer) => timer.delay).sort((a, b) => a - b),
        runTimer(delay) {
            const [id, timer] = [...timers].find(([, found]) => found.delay === delay);
            timers.delete(id);
            timer.handler();
        },
    };
}

test("a script of the page that fails to load shows a message in both languages and the box loads the page again after ten seconds", () => {
    const page = openPage();

    page.fail("SCRIPT");

    const text = page.message().children.map((child) => child.textContent);
    assert.deepEqual(text, [
        "The page could not be loaded. The box tries again by itself.",
        "Không tải được trang. Hộp tự thử lại.",
    ]);
    assert.deepEqual(page.delays(), [10000]);
    assert.equal(page.reloads(), 0);
    page.runTimer(10000);
    assert.equal(page.reloads(), 1);
});

test("an application that reports it could not start gets the message and the new load too", () => {
    const page = openPage();

    page.window.viinBoxStartFailed();

    assert.ok(page.message());
    assert.deepEqual(page.delays(), [10000]);
});

test("a page that is only slow to start is left alone: nothing is shown and nothing is loaded again", () => {
    const page = openPage();

    assert.equal(page.message(), undefined);
    assert.equal(page.delays().length, 0);
});

test("an image or a style sheet that fails to load is no failure of the start", () => {
    const page = openPage();

    page.fail("IMG");
    page.fail("LINK");

    assert.equal(page.message(), undefined);
    assert.equal(page.delays().length, 0);
});

test("the errors of loading are listened for where they can be seen, and failing twice shows one message", () => {
    const page = openPage();

    page.fail("SCRIPT");
    page.fail("SCRIPT");

    assert.equal(page.captures(), true);
    assert.equal(page.body.children.length, 1);
    assert.deepEqual(page.delays(), [10000]);
});
