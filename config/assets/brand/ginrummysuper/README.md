# Gin Rummy Super — brand kit

`generation.brand_kit.load_brand_kit("ginrummysuper")` reads this directory.
It needs four entries and **three are here**. That is a measurement, not a
claim — run it and it says so:

```
BrandKitIncomplete: ... missing ['palette'] ...
Expected names: palette -> brand.yaml | brand.yml
```

**`brand.yaml` is missing on purpose.** The palette was the one deliverable the
operator's 2026-09-10 delivery did not include. A proposed one, derived by
sampling the delivered artwork, sits at
`.planning/brand-palette-PROPOSED.yaml` under a name this loader cannot find.
Sign-off is what turns it into `brand.yaml` here. Until then Phase 3 refuses,
which is the correct behaviour — `generation/brand_kit.py`'s own reason:
*an off-brand render that succeeds is worse than one that refuses* (REQ-025).

## Where each file came from

Everything here is a copy from `GRS/` in the repo root, the operator's
delivery of 2026-09-10. Nothing was generated, retouched or recoloured.

| kit entry | source | note |
|---|---|---|
| `logo.png` | `Gin_Rummy_Super_Logos/Gin_Rummy_Super @1600.png` | The **primary stacked lockup** at the largest delivered size. 1578×1600, RGBA. |
| `fonts/headline.ttf` | `LilitaOne/LilitaOne-Regular.ttf` | SIL OFL 1.1. |
| `fonts/body.ttf` | `Montserrat/Montserrat-Regular.ttf` | SIL OFL 1.1. |
| `brand.yaml` | — | **absent, deliberately.** |

## Two choices I made that you may want to change

Both are one file copy to reverse.

1. **`logo.png` is the primary stacked lockup, not the alternative banner.**
   The restrictions document permits the alternative "for wide,
   height-restricted formats" only, and no social format is wide — 1:1, 4:5
   and 9:16 are square or tall. If the compositor ever needs the banner it
   needs a second entry, and the loader has one logo slot.
2. **`body.ttf` is Montserrat Regular.** Seven static weights plus a variable
   font were delivered; the loader takes one body face. Regular is the
   ordinary choice. If the brand sets body copy in Medium or SemiBold, swap
   the file.

## Verdana was dropped — 2026-09-10, operator

The delivery included `verdanab.ttf`. It is the only non-OFL font in the set:
proprietary Microsoft/Monotype, scoped by the delivered guide to "desktop use
via Windows and macOS system installs", with its next sentence about app and
webfont embedding trailing off before it says what licence that needs.

It would run legally today — the service is LocalSystem on a licensed Windows
box. **The reason to drop it is the decision it would quietly constrain:**
CLAUDE.md still lists desktop-only vs a VPS control plane as an open operator
call, and a Linux box has neither the font nor the licence. Keeping Verdana
would attach a font-licensing cost to one side of an untaken decision, in a
config nobody would think to check when pricing hosting. Lilita One and
Montserrat fill both of this loader's font slots; the stack is now 100% OFL
and runs anywhere.

## ⚠ One obligation this directory does not yet meet

`fonts/LICENCE-as-delivered.txt` is the operator's own summary, not a licence.
**SIL OFL 1.1 requires the full licence text and copyright notice to be
distributed with the font files**, and these files are now committed to a
repository. Add the upstream `OFL.txt` for each family — they ship with the
Google Fonts downloads — before this goes anywhere public. Recorded here
rather than fixed silently because it is a redistribution question, and this
is a copy of someone else's licence obligation, not ours to paraphrase.
