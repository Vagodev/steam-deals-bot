from app.repository import offer_key

def test_offer_key_is_stable():
    assert offer_key({"app_id": 440, "final_cents": 999, "discount_percent": 50}) == "440:999:50"
