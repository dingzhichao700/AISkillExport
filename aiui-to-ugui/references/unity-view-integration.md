# Unity uGUI View Integration

Read this reference after an approved Prefab, UIBinder, and runtime member set
exist, or when a request starts from equivalent project-owned artifacts.

## Ownership boundary

Own presentation behavior: input, event subscriptions, view-local state,
visibility, text, images, progress displays, animation, and calls into business
APIs. Do not decide whether a business action is allowed, calculate its lasting
result, mutate authoritative state directly, design business configuration, or
persist gameplay data. Request those capabilities from `game-feature-logic`.

## Project integration

- Inspect the target project's Panel, View, event, input, and binding patterns.
- Bind panel Prefabs to a `BasePanel` subclass when that is the project convention.
- Define the required constructor and panel layer, and pair `OnOpen` with `OnClose`.
- Route keyboard input through the project's panel operation mechanism.
- Pair open-time event registration with close-time cleanup.
- Preserve approved art, hierarchy, geometry, member selection, text, and effects.
- Add components only when the implemented presentation behavior consumes them or Unity requires them.
- Keep independent runtime GameObjects separate even when they share one Sprite.

## Dynamic presentation

- Bind dynamic content and controls; keep fixed backgrounds private unless they genuinely change at runtime.
- Keep business maxima separate from bitmap geometry. Clamp displayed ratios and restore declared geometry baselines on reopen or pool reuse.
- Build dynamic graph connections from endpoint data and reusable state Sprites, not whole-route preview bitmaps.
- Recompute dynamic geometry and state when topology, layout, or unlock state changes.
- Treat image alignment as declared presentation data, not a visual guess. Rectangle
  alignment is the default. For a resource family explicitly declared as pivot-aligned,
  synchronize the uGUI `Image` RectTransform pivot from the loaded Sprite and keep the
  view's semantic anchor position fixed while variants change. Do not compensate the
  position after changing the pivot, because that cancels semantic-anchor alignment.
- When interchangeable forms, levels, skins, equipment states, or other series may need
  semantic-anchor alignment but no mode is declared, prompt the user to confirm it as
  needed. Apply the decision to the entire replaceable resource family.

## Fixed text sources

When configuring or updating a fixed label in Unity, use the target project's existing localization component or equivalent if the label is in scope. Reuse a defined key when available and keep the project-approved fallback. Verify the preview and runtime display supported by the project. Early design and Figma handoff can continue to use editable sample text.

## Code structure

- Keep View and UI Item classes under the feature module's `view/` directory.
- Keep business mutation behind Control APIs. Views may read display data but must not directly mutate authoritative Models or VOs.
- Preserve generated binder regions and third-party formatting.
- Apply the target project's human-authored C# formatting outside generated regions.
- Add intent-focused comments only at non-obvious lifecycle, asynchronous, state-transition, resource, pooling, numeric, and cross-layer boundaries.

## Validation

Apply the image loading, asynchronous reuse and shared-release checks in [resource production and consumption](resource-production-and-consumption.md) for consumers changed by this task; use the existing project loader.

Include compilation, Prefab references, event cleanup, reopen behavior, input,
display refresh and business API calls affected by this change in the consolidated
check defined in `pipeline.md`; reuse still-valid checks from this same candidate. Report missing or provisional
business interfaces instead of embedding temporary business rules in the View.

Also validate that editor-only ScrollList preview objects cannot be mistaken for
runtime pool objects. In particular, do not name retained preview objects with the
runtime convention `{Template}(Clone)`.

Prefer independent `Image` objects for established semantic icons such as currencies,
ratings, or resource costs instead of relying on special font glyphs. Before UI handoff,
check the actual displayed text against the selected TextMeshPro font assets; complete
missing static glyph coverage or configure an appropriate fallback rather than accepting
missing-glyph boxes.

## Viewport and safe-area integration

For responsive layouts or platform overlays, follow [viewport-safe-area.md](viewport-safe-area.md) and the project’s shared adaptation service. Preserve the distinction between project design dimensions and the actual viewport.

## Existing screens and cross-screen acceptance

For an existing screen revision, follow [existing-screen-revision.md](existing-screen-revision.md).
Inspect scripts and runtime initialization that can override approved geometry,
text, colors or visibility. Verify the normal game entry after layout settles,
including reopen and pool reuse. Record child-screen opening context, navigation
list/order, return restoration and refresh ownership; an independently working
popup is not proof that the complete navigation path works.
