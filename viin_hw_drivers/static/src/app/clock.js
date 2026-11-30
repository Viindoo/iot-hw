/* How the clock of the box differs from the clock of the server, in the words of the row that shows it. */

/* `difference` is the seconds the server is ahead of the box, negative when the box is ahead: the row says who is
   ahead and by how many seconds, never "ahead by minus some". */
export function clockGap(difference) {
    return {
        label: difference < 0 ? "clock.box_ahead" : "clock.difference",
        seconds: Math.abs(difference),
    };
}
