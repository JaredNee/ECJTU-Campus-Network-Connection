# Third-party notices and license scope

## Project license

Original source code, tests, tools and original documentation in this repository
are released under the root [MIT License](LICENSE).

The MIT License does **not** grant rights to third-party trademarks, characters,
characters' pixel artwork, or the visual preview files containing that artwork.

## Claude pixel imagery

- `assets/mascot/claude-front.png`, the other still sprites under `assets/mascot/`,
  `assets/mascot/motion.json`, `assets/mascot/motion/*.png`, and the UI screenshots /
  animation previews under `docs/` contain a simplified **Claude** pixel character.
- These visuals are original simplified pixel edits made from reference images
  supplied to the project author by the user for this project. They are not official
  Anthropic assets and are not claimed to be licensed or endorsed by Anthropic.
- Claude and the Claude/Clawd character names and likenesses belong to Anthropic.
  No trademark, character, or official-affiliation rights are granted by this project.
- If you fork or redistribute the project's non-code visuals, you are responsible for
  confirming that your use of the character imagery is permitted. If that is not clear,
  remove `assets/mascot/`, the animation previews and the screenshots that contain the
  character before distributing, and keep only the original code / text.

## Design reference

The animation states, timing table and reduced-motion design were informed by studying
the non-official theme plugin
[Nwflower/dsh-claude-style](https://github.com/Nwflower/dsh-claude-style)
(master tree at `7100ccef27e11fdb116bd553eb97ff2daa5d6e78`).

- That project's own code is MIT-licensed; its rendering-engine parts have separate
  terms.
- Its `LICENSE` and crab artwork notice state that the Clawd / pixel-crab frames are
  **not** covered by MIT and that rights in the character remain with Anthropic.
- This project did not copy or include any frames, fonts, code files, generated bundles,
  or other assets from that repository. The local animation frames were generated only
  from the user-provided `assets/mascot/claude-front.png` using
  `tools/generate_mascot_motion.py`; see that file for the exact original edits.

## Fonts and runtime

- No third-party font files, JavaScript bundles, CDNs or animation libraries are included.
- The UI requests an installed system font (Microsoft YaHei UI / fallback) at runtime.
- The application uses the Python standard library only. `Pillow` is an optional
  development dependency of the two `tools/` preview / generation scripts and is not
  bundled or required at runtime.
- Public connectivity-check endpoints listed in `config.py` belong to their respective
  operators; this project is independent and does not claim endorsement by them.

## Distribution checklist

Before any public release, redistribution, or commercial use, confirm the school's policy
on publishing this tool and confirm the character-art redistribution position. If those
confirmations are not available, distribute only the original code and text without the
character imagery.
