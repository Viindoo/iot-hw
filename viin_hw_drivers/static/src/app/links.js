/* The one place for the web addresses and contacts the page shows. */

export const SITE = "https://viindoo.com";
export const SUPPORT_URL = `${SITE}/ticket`;
const IOT_CHAPTER = "applications/internet-of-things.html";

/* The chapter of the user guide on the IoT box for a series and a language; the guide puts `vi` after the series. */
export function documentationUrl(series, language) {
    if (!series) {
        return `${SITE}/documentation`;
    }
    const segment = language === "vi" ? "/vi" : "";
    return `${SITE}/documentation/${encodeURIComponent(series)}${segment}/${IOT_CHAPTER}`;
}
