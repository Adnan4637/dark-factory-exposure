# House style

The visual style of every interface this factory builds.
It is about look and behaviour only: the job decides what the interface contains.
If the job asks for something different, the job wins.

## Character

Warm, bold and direct, like a printed poster on a clean desk.
Large dark headings on a cream ground, white cards with thin borders, and one bright mint action.
Do not use the name, logo or drawings of any other company.

## Colour

| Name | Value | Use |
| --- | --- | --- |
| Cream | #FFFBE6 | Page ground |
| White | #FFFFFF | Cards, tables and fields |
| Ink | #272727 | Text, headings and the dark top band |
| Muted | #5F5D55 | Secondary text |
| Line | #E4DFC8 | Borders of cards and rows |
| Control line | #7D7A6F | Borders of fields and secondary buttons |
| Mint | #00DF9F | The main action, selection and good states, always with ink text |
| Violet | #6A3FD6 | Links and keyboard focus |
| Red | #B8232A | Errors and what needs attention now |

- Mint is a background, never a text colour on cream or white.
- Red is only for trouble. When everything is fine, no red is visible.
- Colour never carries a meaning alone: add a word or a shape.

## Type

- Headings: Bricolage Grotesque, weight 700 to 800, tight line height. Text: DM Sans.
- Package both fonts with the product, with a system font as fallback. The product must look right with no network.
- Page title 40 to 56 px, section title 24 to 28 px, text 16 px, nothing below 13 px.
- Large figures use the heading font. Figures in columns are aligned to the right with digits of equal width.
- Labels are short and in sentence case.

## Shape and layout

- Buttons are full pills, at least 44 px high. Cards have a 12 px radius, a thin border and no heavy shadow.
- A dark band across the top holds the title and the main state. The most important figures come right below it, then the detail.
- One main action for each view. Secondary actions are outlined.
- Content is up to 1200 px wide, with a margin of at least 16 px.
- On a phone, columns become one, and the page never scrolls sideways. A wide table scrolls inside its own card or becomes a list.

## States

- Loading: keep the layout and say what is loading. Do not flash.
- Empty: say in one sentence what is missing and what to do next.
- Error: say what failed and offer to try again. Keep the last good data visible and marked as old.
- Every control has a visible style for hover, keyboard focus, pressed and disabled.

## Before handing over

- Look at it at 360, 768 and 1280 px, with no data, with a little and with a lot.
- Use it with the keyboard only.
- Turn motion off when the user's system asks for less motion.
- Fix what looks out of line, cut or crowded, even when no test complains.
