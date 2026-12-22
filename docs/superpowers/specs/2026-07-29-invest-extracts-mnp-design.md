# Invest extracts × MNP genplan — design

Date: 2026-07-29  
Status: approved (user: ok / option C)

## Goal

Adapt **выкопировки** to the new local MNP genplan stack: extract detail map with hybrid MNP layers + click annotation panel (no balloons), and compute intersecting land-use zones for the extract contour.

## In scope

- Extract detail map: MNP raster/vector (local store) + extract polygon on top
- Side annotation panel on click (extract / MNP zone); no Yandex balloons
- Intersection service against `InvestMnpFeature` (bbox + polygon test, no PostGIS)
- UI block «Зоны генплана» + recalc after mock/import/verify
- Persist snapshot in `InvestExtract.external_ids["mnp_intersections"]`
- Optional stop-factor for configurable «hard» classids

## Out of scope

- Draw-on-map editor, live Rosreestr, geodesic area accuracy, full GIS topology

## Settings

- `INVEST_MNP_EXTRACT_HARD_CLASSIDS` — comma list (default: `701010800,701010301`)

## Tests

- Intersection helper unit test
- Detail page exposes MNP toggles / annotation / intersections block
- Recalc stores `external_ids.mnp_intersections`
