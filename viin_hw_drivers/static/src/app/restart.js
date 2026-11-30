/* Whether the box restarted, as the page tells it while it waits. */

/* A restart was seen when the box was out of reach at one look, or when it answers with another start than the one
   it answered with before: a restart over between two looks leaves no outage to see. A page that never had an
   answer from the box has no start to compare, and sees a restart only by the outage. */
export function restartSeen(wentDown, startBefore, startNow) {
    return wentDown || (startBefore !== undefined && startNow !== startBefore);
}
