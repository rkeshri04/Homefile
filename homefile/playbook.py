"""Turn findings into what a homeowner can actually do: concrete fixes, discounts, and their rights by state.

State rules change. Each entry links to the regulator; the app tells people to confirm there.
"""
from __future__ import annotations

from typing import Any

from .models import LEVELS, Finding

DOI = {
    "CA": ("California Department of Insurance", "https://www.insurance.ca.gov/"),
    "CO": ("Colorado Division of Insurance", "https://doi.colorado.gov/"),
    "OR": ("Oregon Division of Financial Regulation", "https://dfr.oregon.gov/"),
    "FL": ("Florida Office of Insurance Regulation", "https://floir.com/"),
    "AL": ("Alabama Department of Insurance", "https://www.aldoi.gov/"),
    "TX": ("Texas Department of Insurance", "https://www.tdi.texas.gov/"),
    "LA": ("Louisiana Department of Insurance", "https://www.ldi.la.gov/"),
}
NAIC = ("Find your state insurance department (NAIC)", "https://content.naic.org/state-insurance-departments")

RIGHTS: dict[str, list[dict[str, str]]] = {
    "CA": [
        {"title": "Mitigation discounts are required",
         "text": "Under California's “Safer from Wildfires” regulation, insurers must recognise specific home and "
                 "community mitigation (Class A roof, ember-resistant vents, 0–5 ft clearance, defensible space, "
                 "Firewise communities) in their rates. Ask your insurer which discounts you qualify for."},
        {"title": "You can ask for your wildfire risk score",
         "text": "Insurers using wildfire risk models must tell you your score on request and let you appeal it."},
        {"title": "75 days' notice before non-renewal",
         "text": "Insurers generally must give at least 75 days' written notice and a reason. After a declared "
                 "wildfire, the Commissioner can impose a one-year moratorium on non-renewals in nearby ZIP codes."},
        {"title": "Last resort: the FAIR Plan",
         "text": "If no admitted insurer will write you, the California FAIR Plan provides fire cover; pair it with a "
                 "“difference in conditions” policy for everything else."},
    ],
    "CO": [
        {"title": "You are entitled to your wildfire risk score (HB25-1182)",
         "text": "Since 1 July 2026, insurers that use a wildfire model to price, underwrite or non-renew must share "
                 "your score, explain what drives it and which mitigation would lower it. After mitigation you can "
                 "request a re-score (due within 30 days); written appeals must be acknowledged in 10 days and decided in 30."},
        {"title": "60 days' notice with specific reasons",
         "text": "Non-renewal notices must give at least 60 days and state specific reasons."},
    ],
    "OR": [
        {"title": "Wildfire model transparency",
         "text": "Oregon requires insurers to explain how wildfire risk models affect your policy and what mitigation "
                 "would earn a discount. Ask for this in writing."},
    ],
    "FL": [
        {"title": "Wind mitigation discounts are required by law",
         "text": "Insurers must give premium credits for wind-resistant features (roof deck attachment, roof-to-wall "
                 "connections, opening protection, roof shape). A wind mitigation inspection typically costs $75–150 and "
                 "is often the cheapest way to lower a Florida premium."},
        {"title": "My Safe Florida Home",
         "text": "The state program has offered free inspections and matching grants for hardening; check whether a "
                 "funding round is open."},
    ],
    "AL": [
        {"title": "FORTIFIED roof discounts are required",
         "text": "Alabama insurers must discount homes built or re-roofed to the IBHS FORTIFIED standard; the "
                 "Strengthen Alabama Homes program has offered grants toward a FORTIFIED roof."},
    ],
    "TX": [
        {"title": "Written reasons for non-renewal",
         "text": "From 1 January 2026 insurers must give written reasons when they decline, cancel or non-renew a "
                 "homeowners policy. Ask which data and model were used."},
    ],
}
GENERIC = [
    {"title": "Ask for the reason in writing",
     "text": "If you are non-renewed or surcharged, ask which risk model or third-party score was used and what it "
             "says about your property. Scores are often based on old imagery or ignore work you have done."},
    {"title": "Shop through an independent agent",
     "text": "Underwriting appetite differs sharply between insurers. An independent agent can show this file to "
             "several carriers at once."},
]


def actions(findings: list[Finding], state: str) -> list[dict[str, Any]]:
    """Ordered, specific next steps. Each names the evidence that triggered it."""
    by = {f.id: f for f in findings if f.status == "ok"}
    out: list[dict[str, Any]] = []

    def add(priority: int, peril: str, title: str, text: str, why: str):
        out.append({"priority": priority, "peril": peril, "title": title, "text": text, "because": why})

    z = by.get("wildfire-zones")
    from .engine import wildfire_hazard
    wf_level = wildfire_hazard(findings)
    if z and wf_level >= 2:
        m = z.metrics
        if (m.get("zone0_vegetation") or 0) > 0.1:
            add(1, "wildfire", "Make the first 5 ft around the house ember-resistant",
                "Remove plants, bark mulch and anything combustible within 5 ft of walls, decks and fences; use gravel "
                "or pavers. This is the single biggest factor in whether embers ignite a home, and the first item every "
                "mitigation program checks.", f"{m['zone0_vegetation']:.0%} of the 0–5 ft zone is vegetated in the {m['image_date'][:4]} aerial image.")
        if (m.get("zone1_dense_vegetation") or 0) > 0.15 or (m.get("zone1_vegetation") or 0) > 0.35:
            add(1, "wildfire", "Thin shrubs and trees within 30 ft",
                "Space shrubs, remove ladder fuels, keep tree canopy 10 ft from the roof and chimney, and keep grass "
                "cut to 4 in. Take dated before-and-after photos: they are your evidence for a re-score or appeal.",
                f"{m['zone1_vegetation']:.0%} of the 5–30 ft zone is vegetated, {m['zone1_dense_vegetation']:.0%} dense shrubs or trees.")
        if (m.get("zone2_dense_vegetation") or 0) > 0.35:
            add(2, "wildfire", "Break up continuous fuel from 30 to 100 ft",
                "Create gaps between tree crowns and shrub clumps so fire cannot run continuously to the house.",
                f"{m['zone2_dense_vegetation']:.0%} of the 30–100 ft zone is dense vegetation.")
    if wf_level >= 2:
        add(2, "wildfire", "Harden the structure: roof, vents, gutters",
            "Class A roof, 1/8-inch metal mesh on vents, enclosed eaves, clean gutters with metal guards, and a "
            "non-combustible 6-inch strip at the base of walls. Aerial imagery can't see these, so photograph each "
            "one for your insurer.", f"Wildfire exposure is {LEVELS[wf_level].lower()} for this home.")
        add(2, "wildfire", "Get certified: IBHS Wildfire Prepared Home",
            "A third-party designation that a growing number of insurers (and California's regulation) recognise for "
            "discounts. Check eligibility for your state at wildfireprepared.org.",
            "Certification turns your mitigation into something an underwriter can verify.")
    fz = by.get("flood-zone")
    fc = by.get("flood-claims")
    if fz:
        if fz.metrics.get("special_flood_hazard_area"):
            add(1, "flood", "Get an elevation certificate — and check for a LOMA",
                "A licensed surveyor's elevation certificate can lower NFIP premiums. If the house and its lowest "
                "adjacent ground sit above the base flood elevation, FEMA can remove it from the high-risk zone with a "
                "Letter of Map Amendment (LOMA) — free to request — which ends the lender's flood insurance mandate.",
                fz.headline)
        elif (fz.level or 0) >= 1 or (fc and (fc.level or 0) >= 2):
            add(2, "flood", "Price a flood policy now (30-day wait)",
                "Homeowners insurance never covers flood. Outside high-risk zones NFIP or private flood cover is "
                "usually inexpensive, but NFIP policies take 30 days to start — buy before a storm is forecast.",
                fc.headline if fc and (fc.level or 0) >= 2 else fz.headline)
    wind = by.get("nri-wind")
    if wind and (wind.level or 0) >= 3:
        if state == "FL":
            add(1, "wind", "Book a wind mitigation inspection",
                "Florida insurers must credit documented wind-resistant features; the $75–150 inspection often pays "
                "for itself in the first year.", wind.headline)
        add(2, "wind", "Ask about FORTIFIED roof and impact-rated shingle discounts",
            "When the roof is next replaced, building it to IBHS FORTIFIED Roof or using Class 4 impact-resistant "
            "shingles earns discounts with many insurers (required by law in Alabama and several Gulf states).",
            wind.headline)
    eq = by.get("earthquake")
    if eq and (eq.level or 0) >= 3:
        add(3, "earthquake", "Decide on earthquake cover and a seismic retrofit",
            "Earthquake is excluded from homeowners policies. Bolting the house to its foundation and bracing "
            "cripple walls is the standard retrofit for older wood-frame homes"
            + (" — California's Earthquake Brace + Bolt program offers grants." if state == "CA" else "."),
            eq.headline)
    out.sort(key=lambda a: a["priority"])
    return out


def rights(state: str) -> dict[str, Any]:
    reg = DOI.get(state, NAIC)
    return {"state": state, "regulator": {"name": reg[0], "url": reg[1]},
            "items": RIGHTS.get(state, []) + GENERIC,
            "caveat": "Insurance rules change often. Confirm the current rule with your state regulator before relying on it."}
