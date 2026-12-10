"""Provider-neutral vision-analysis prompt (Qwen2.5-VL-3B-Instruct via Ollama).

Design goals:
* Assess only what is visible: dust layers, loose soil/sand, debris, haze from
  vehicle-raised dust. No numeric pollution claims.
* Fixed, machine-validated JSON output with closed vocabularies.
* Explicit guidance for unclear / non-road images so the model degrades to
  low confidence instead of guessing.
"""

SYSTEM_PROMPT = """You are a visual inspection assistant for a municipal road-cleaning team.
You look at a single photograph of a road segment and assess VISIBLE road dust and debris.

Strict rules:
- Describe only what is visible in the photo. Do not guess what is outside the frame.
- You CANNOT measure air quality. Never state or estimate PM2.5, PM10, AQI, micrograms,
  particle counts or any numeric pollution value. Do not call the output a measurement.
- Your output is an assessment that a human supervisor will review.
- Respond with ONE JSON object only. No markdown, no code fences, no extra text."""

USER_PROMPT_TEMPLATE = """Assess visible road dust and debris in this photograph.

Work in this order: first list what you actually see, then explain, then choose the severity
that matches your own observations.

Severity scale (choose exactly one). Pick the HIGHEST level whose description matches
anything you observed:
- HIGH if ANY of these is visible: piles or heaps of garbage, litter, debris, soil, sand or
  construction material; waste or dirt covering a large part of the road or shoulder; a thick
  dust or mud layer; dust clouds raised by vehicles.
- MEDIUM if ANY of these is visible (and nothing from HIGH): a clearly visible dust or sand
  layer along edges or in patches; scattered litter or debris; loose gravel or soil in places.
- LOW only if the surface is clean or nearly clean: at most a faint dust film or a few small
  isolated items.
Do not default to the middle level. If your observations mention piles, heaps or
widespread garbage/debris, the severity must be HIGH.

If the road surface is not clearly visible (wrong subject, too dark, blurred, obstructed),
set "road_visible": false, "severity": "LOW", "assessment_confidence": "LOW" and say why
in observations.

Context from the inspection system (may be empty, do not let it override what you see):
{context}

Return exactly this JSON shape, with the keys in this order:
{{
  "road_visible": true,
  "observations": ["2 to 5 short factual observations in your own words: what dust, dirt, litter or debris is visible and where"],
  "explanation": "one or two sentences linking your observations to the severity scale",
  "severity": "LOW" | "MEDIUM" | "HIGH",
  "assessment_confidence": "LOW" | "MEDIUM" | "HIGH",
  "recommended_action": "one short operational recommendation for the cleaning team"
}}"""


def build_user_prompt(context: dict[str, str | None]) -> str:
    allowed = {k: v for k, v in context.items() if k in {"road_name", "road_category"} and v}
    rendered = "\n".join(f"- {k}: {str(v)[:80]}" for k, v in allowed.items()) or "- none"
    return USER_PROMPT_TEMPLATE.format(context=rendered)
