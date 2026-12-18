---
# gstack: design-md-format=spec
name: LaneSure claims desk
description: A well-kept claim file. Paper, ink and a mono receipt; quiet, exact, and every answer shows where it came from.
colors:
  paper: "#F4F5F2"
  surface: "#FFFFFF"
  text: "#16201C"
  text-muted: "#5E6B65"
  rule: "#D5DAD6"
  primary: "#0E5E4E"
  primary-hover: "#0A4A3D"
  primary-tint: "#E3EFEA"
  on-primary: "#FFFFFF"
  error: "#B42318"
  error-tint: "#FBEAE8"
  warning: "#A15C07"
  warning-tint: "#FBF0DF"
  success: "#0E5E4E"
  dark-paper: "#101614"
  dark-surface: "#18201D"
  dark-text: "#E6ECE8"
  dark-text-muted: "#97A39D"
  dark-rule: "#2C3632"
  dark-primary: "#4FB59A"
  dark-primary-hover: "#6CC7AE"
  dark-primary-tint: "#17302A"
  dark-on-primary: "#0B1311"
  dark-error: "#F0857A"
  dark-error-tint: "#3A1D1A"
  dark-warning: "#E0A453"
  dark-warning-tint: "#33281A"
typography:
  display:
    fontFamily: Cabinet Grotesk
    fontWeight: 800
    fontSize: clamp(34px, 5vw, 52px)
    lineHeight: 1.02
    letterSpacing: -0.02em
  heading:
    fontFamily: Cabinet Grotesk
    fontWeight: 800
    fontSize: 30px
    lineHeight: 1.1
    letterSpacing: -0.01em
  answer:
    fontFamily: Source Sans 3
    fontWeight: 400
    fontSize: 20px
    lineHeight: 1.5
  body:
    fontFamily: Source Sans 3
    fontWeight: 400
    fontSize: 17px
    lineHeight: 1.55
  label:
    fontFamily: JetBrains Mono
    fontWeight: 600
    fontSize: 12px
    letterSpacing: 0.06em
  mono:
    fontFamily: JetBrains Mono
    fontWeight: 400
    fontSize: 14px
    fontFeature: tnum
  total:
    fontFamily: JetBrains Mono
    fontWeight: 600
    fontSize: 26px
    fontFeature: tnum
rounded:
  sm: 4px
  md: 6px
  lg: 10px
  full: 9999px
spacing:
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 32px
  2xl: 56px
  3xl: 72px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.md}"
    padding: 9px 18px
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  button-ghost:
    backgroundColor: transparent
    borderColor: "{colors.rule}"
    rounded: "{rounded.md}"
  button-live:
    backgroundColor: "{colors.error-tint}"
    textColor: "{colors.error}"
    borderColor: "{colors.error}"
  input:
    backgroundColor: "{colors.surface}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.lg}"
  answer:
    backgroundColor: "{colors.surface}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.lg}"
  stamp-declined:
    textColor: "{colors.error}"
    borderColor: "{colors.error}"
    rounded: "{rounded.sm}"
  rule-note:
    backgroundColor: "{colors.error-tint}"
    rounded: "{rounded.md}"
  missing-note:
    backgroundColor: "{colors.warning-tint}"
    rounded: "{rounded.md}"
---

# LaneSure claims desk

## Overview

**Creative North Star:** A well-kept claim file. The answer reads like a stamped document and the sources read like an itemised receipt, because this assistant is judged on whether it can prove what it says.
**Product context:** AI assistant for LaneSure General Insurance's motor claims desk. Customers, claims executives and claims managers ask in plain words, typed or spoken, and get an answer with clause-level sources, a value, or a refusal. Single-page web app (`app/web/index.html`), seen mostly through an 8 to 10 minute demo video.
**Mode per surface:** Claims desk page: Operate. Demo video: Experience (zoomed screen recording, so type must stay legible at 1080p).
**Reference sites:** acko.com (Euclid Circular B, black 10px-radius buttons, light grey ground), inkeep.com (Neue Haas Grotesk Display 400, #FCFBF8 ground, blue pill buttons), perplexity.ai (answer with superscript citations). lemonade.com was blocked by a bot check.
**Memorable thing:** Every answer shows its receipt.
**Key characteristics:**
- The receipt (sources) is as prominent as the answer, set in mono like an itemised bill.
- The rupee value is the receipt's total line, big and tabular.
- A refusal is a red DECLINED stamp plus the rule that applied, which reads as policy, not failure.
- Paper and ink, no chat bubbles, no gradients.

## Colors

**Strategy:** Committed. Evidence green owns the primary action and the "sources checked" mark. Stamp red appears only on a refusal or the live-mic button. Amber appears only when data is missing or unreadable. Everything else is paper, ink and hairline rules.
**Light or dark:** Light by default. The scene is a claims desk under office light, plus a projector or a recorded screen for judges. Dark is supported through `prefers-color-scheme` and a toggle. Dark surfaces step up in lightness (paper, then surface) so the answer card still lifts off the page, and green, red and amber are lifted to keep 4.5:1 contrast on the dark surface.
Tints (`primary-tint`, `error-tint`, `warning-tint`) are backgrounds for notes, never text colors. A state is shown with a tint, an icon or a label, never with a colored card edge.

## Typography

Three faces, one per job. The header asks, the body answers, the mono proves.
- **Cabinet Grotesk 800** (Fontshare, ITF Free Font License): brand, page headline and section headings only. Never body text.
- **Source Sans 3 400/600** (Google Fonts, OFL): answer text at 20px and UI at 17px. Plain and readable at speed, with good rupee and Indic-name rendering.
- **JetBrains Mono 400/600** (Google Fonts, OFL), tabular numbers: receipt lines, claim ids, clause and page references, ₹ amounts, labels. Inline ids inside answer text use mono with `white-space: nowrap`.

Loading:
```html
<link href="https://fonts.googleapis.com/css2?family=Source+Sans+3:wght@400;600&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">
<link href="https://api.fontshare.com/v2/css?f[]=cabinet-grotesk@500,700,800&display=swap" rel="stylesheet">
```
Scale: 52 / 30 / 26 (total) / 20 (answer) / 17 (UI) / 14 (receipt) / 12 (label). Each level differs by more than weight.

## Layout

One column, max 760px, 16px side gutter. Order is fixed: top bar (brand + "Signed in as") → ask box → answer document(s), newest first. No sidebar. The column reads well when a screen recording is zoomed in. Section rhythm: 56px above the headline, 24px between answer documents, 72px between system sections. Below 560px, receipt locations wrap under their source line.

## Elevation & Depth

Flat. Depth comes from paper vs surface and 1px `rule` borders. No shadows on cards, no glow. The only heavy line is the 2px ink rule above the Value total. The dashed 2px "tear line" separates answer from receipt.

## Shapes

`lg` 10px for the ask box and answer documents. `md` 6px for buttons, selects and notes inside a document (inner radius smaller than outer). `sm` 4px for the DECLINED stamp, which should look stamped, not bubbly. No pill buttons.

## Components

- **Ask box:** label, textarea (19px), action row with Ask (primary), Speak or Stop listening (live), Stop reading aloud (ghost), and the conversation id in mono on the right. While listening, a pulsing red dot and a mono "You said:" line show the transcript as it arrives.
- **Answer document:** head row (mono label "Answer · read aloud" and green "✓ N sources checked"), answer text, tear line, Receipt. Receipt lines are numbered 01, 02 and so on, with source · clause on the left and page or row on the right. Value total line last, shown only when `value` is not null.
- **Declined:** DECLINED stamp in the head row, a polite answer that offers what the user *can* ask, then a red-tint "Rule applied:" note in mono. No receipt unless the refusal cites a document.
- **Partial:** "Answer · partial" label, an amber-tint "Missing:" note naming what was absent or unreadable, then the receipt of what was used.
- **Loading:** a head label naming what is being checked ("Checking 3 documents and the claims database…") plus 3 shimmer lines.
- **Error:** amber label "Service didn't respond", a plain sentence saying the question is kept, and a Try again ghost button.
- **States for all buttons:** hover darkens (primary) or tints (ghost); `:focus-visible` gets a 2px primary outline at 2px offset; disabled is 50% opacity with `not-allowed` cursor.

## Do's and Don'ts

- Do show every source as its own receipt line with document, clause and page or row.
- Do put the ₹ value on the receipt's total line in JetBrains Mono 600, not inside a badge.
- Do write refusals that name the rule and offer a next question.
- Do use mono for every claim id, policy number, clause and amount.
- Do design the loading, partial, error and empty states, not only the happy path.
- Don't use chat bubbles, avatars or a typing-dots animation.
- Don't use red for anything except a refusal or the live mic.
- Don't use system-ui as the primary face, emoji in buttons, gradients, pill buttons or card shadows.
- Don't show superscript footnote numbers instead of a receipt.

## Motion

- **Approach:** minimal-functional.
- **Easing:** enter(ease-out) exit(ease-in) move(ease-in-out)
- **Duration:** micro 100ms (button hover 150ms), short 250ms (receipt line), loading shimmer 1.4s loop, live dot 1.2s loop.
- **The one authored moment:** when an answer lands, receipt lines print in one by one, 60ms apart, each fading in from 3px above. All motion is off under `prefers-reduced-motion`.

## Decisions Log
| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-12-19 | Initial design system created | /design-consultation. Research on acko.com, inkeep.com and perplexity.ai found that no claims or AI-support product makes evidence the hero. Memorable thing: "Every answer shows its receipt." |
| 2026-12-19 | Receipt-as-hero, DECLINED stamp, mono live transcript | Deliberate risks, approved. Tie the visuals to what's scored (clause-level sources, correct refusals, D9 voice). |
| 2026-12-19 | Light default, dark supported | Use scene: office claims desk plus a projected or recorded demo. |
