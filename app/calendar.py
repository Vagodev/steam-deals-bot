from datetime import date

SOURCE = "https://partner.steamgames.com/doc/marketing/upcoming_events?l=brazilian"
EVENTS = [
    ("Promoção de Inverno Steam 2026", date(2026, 12, 17), date(2027, 1, 4),
     "https://partner.steamgames.com/doc/marketing/upcoming_events/2026_winter_sale"),
    ("Promoção de Primavera Steam 2027", date(2027, 3, 18), date(2027, 3, 25), SOURCE),
    ("Promoção de Verão Steam 2027", date(2027, 6, 24), date(2027, 7, 8), SOURCE),
]
