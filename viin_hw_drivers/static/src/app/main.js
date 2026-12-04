/* Starts the box page: loads the texts, picks the language, mounts the application. */
/* global owl */

import { Homepage } from "./Homepage.js";
import { initialLanguage, loadTexts, setLanguage } from "./i18n.js";
import { refresh } from "./poll.js";
import { store } from "./store.js";

const { mount } = owl;

async function start() {
    await loadTexts();
    const language = initialLanguage();
    setLanguage(language);
    store.language = language;
    await mount(Homepage, document.body, {
        env: { refresh },
        dev: new URLSearchParams(window.location.search).has("debug"),
    });
}

/* The start guard of the page (views/start_guard.js) tells the person and loads the page again. */
start().catch((error) => {
    console.error("The box page could not start", error);
    window.viinBoxStartFailed();
});
