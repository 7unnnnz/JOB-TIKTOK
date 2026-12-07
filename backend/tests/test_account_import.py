import pytest
import sys
import json
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.account_service import parse_account_line, parse_bulk_accounts, is_header_line

SAMPLE_RAW_ACC = "user202315844786|Reg@61484VI|msToken=xyz123;sessionid=81f7ebcc267e;sid_tt=81f7ebcc|emilysmith5zfm42my@hotmail.com|inh119h55|2FA_SECRET|UUID|recovery@smvmail.com|Vietnam|Photo ok|device123"

SAMPLE_BASE64_ACC = "user2672147326623|Reg@90484VI|bXNUb2tlbj14eXoxMjM7c2Vzc2lvbmlkPTgxZjdlYmNjMjY3ZTtzaWRfdHQ9ODFmN2ViY2M=|josephyoungx95qprww@hotmail.com|2vyo1dk7s|2FA|UUID|recovery@smvmail.com"

SAMPLE_8_COL_ACC_1 = (
    "1|user202315844786|Reg@61484VI|emilysmith5zfm42my@hotmail.com|inh119h55|"
    "M.C520_BAY.0.U.MsaArtifacts.-CppQxNwrglno4ZutCWbkyi7p4XB3b9ncf6C6opNkWlYVjyPY!plTfIAgqvqTnw0qulDOBVPyQ3C*ykwcPeyMVfHAYuZ156H63bDLcIrsmpsH0qfLoOS3KFrtE15VaixQp4T9OiX7Fy1QqbyAXMAmYOyz!58H6!9LqE0gaBI2zuFi*1PtzHPqHZTSczcYjSJru2KRaGh!Gaqpv!Dvrueyut8l*fe375xXTbbp1hQz5s8SRhhBcr3gTAWlwiAFFTzRCT*CstXMA02Yy7VQxYHdwlNgQAft8!UwLCUuclANwR2vs*Ee46kXwsXF4DvDcKfOAo2GTJAvsag0IRPrImG8nPsmlUUj1miQLscmqUTZ!!cFjrraTl12Gxcue0Pdrf7J7ZsoTJO9c54fLJTHp58cudQ!T8OesYYjX7K9QHNa2ook|"
    "81f7ebcc267e20d944284030acd3e146|"
    "msToken=jfdqsT8sLPT9azNunU5b6BLITfkP83Msi0XoGsBEXlh-lyUFSZX7B1ve5SYo4OGt20X2zpBCgssaGWxqDd64vkqbGOcw8b1yV9irIsHJglGVzClP8n74-KJYQFNOdgDu7l-z35lse4OaPSQ62FBDdMUVize4M-1p7F2DVoGm;tt_csrf_token=DU4V9BBM-kTOjgJrDjJOCkZrSBn-Z1TFWpFg;sessionid=81f7ebcc267e20d944284030acd3e146;store-country-code=vn;"
)

SAMPLE_8_COL_ACC_2 = (
    "2|user5760992399697|Reg@33253VI|robertjacksonqhhtzonw@hotmail.com|7ru9t0e5t|"
    "M.C502_BAY.0.U.MsaArtifacts.-CvBsQfavOzZ8pDmoQo*oA2akPs1GWpK*KZdzgc31WcoL54Dh6!2LvfOcHtOwT6SjSaRcf!oH8ZKCOJsmV*C0C7mL9ZpohPS!XnS2cd*p8ni0UpirvYx3Pn4LCdA1AiRb3xVZI8w61xCjBN8l*RuQ0MrJmL4K8!*O4cRDx1A!hwBLVK*d7OXfuQt3XCaVa7ydpGW5rBSul8tcW4rUn6LwmNbhrzQotKr4TjuvKt1uBoKKjwQ6hB4OSjGS66EZXtT3qSmn9ExuT3EAXxBKbtBTakCJTohMh1fgWBWdYkE9geNQRiL3iO5WuYV*M9RnCQ3UfW74Q6Nh*NpN7zKgY6qmnFH5idwXvKfyLIgVjGi8PPUuJ4uoXhsAVm*vazFaOEYBi!*3QJufkaZn2*4A*wpEy8zAIIBrWpldG4SlMK6iaY2E|"
    "aeeb1f752e0cb1296f6f2c75419d4e6a|"
    '[{"name": "tt_chain_token", "value": "FC6mfdBof1yEvR+tE8KrcQ==", "domain": ".tiktok.com", "path": "/", "secure": true}, {"name": "sessionid", "value": "aeeb1f752e0cb1296f6f2c75419d4e6a", "domain": ".tiktok.com", "path": "/", "secure": true}]'
)

def test_parse_plain_cookie_line():
    parsed = parse_account_line(SAMPLE_RAW_ACC)
    assert parsed is not None
    assert parsed["username"] == "user202315844786"
    assert parsed["password"] == "Reg@61484VI"
    assert "sessionid=81f7ebcc267e" in parsed["cookie_raw"]
    assert parsed["email"] == "emilysmith5zfm42my@hotmail.com"
    assert parsed["email_password"] == "inh119h55"
    assert parsed["two_factor_secret"] == "2FA_SECRET"
    assert parsed["recovery_email"] == "recovery@smvmail.com"

def test_parse_base64_cookie_line():
    parsed = parse_account_line(SAMPLE_BASE64_ACC)
    assert parsed is not None
    assert parsed["username"] == "user2672147326623"
    assert parsed["password"] == "Reg@90484VI"
    assert "sessionid=81f7ebcc267e" in parsed["cookie_raw"]
    assert parsed["email"] == "josephyoungx95qprww@hotmail.com"

def test_parse_bulk_glued_lines():
    glued = f"{SAMPLE_RAW_ACC}user99999999|MyPass123|sessionid=abcde123;sid_tt=abcde123|mail@hot.com"
    items = parse_bulk_accounts(glued)
    assert len(items) == 2
    assert items[0]["username"] == "user202315844786"
    assert items[1]["username"] == "user99999999"

def test_parse_8_column_format_line1():
    parsed = parse_account_line(SAMPLE_8_COL_ACC_1)
    assert parsed is not None
    assert parsed["username"] == "user202315844786"
    assert parsed["password"] == "Reg@61484VI"
    assert parsed["email"] == "emilysmith5zfm42my@hotmail.com"
    assert parsed["email_password"] == "inh119h55"
    assert parsed["two_factor_secret"].startswith("M.C520_BAY")
    assert parsed["session_id"] == "81f7ebcc267e20d944284030acd3e146"
    assert "sessionid=81f7ebcc267e20d944284030acd3e146" in parsed["cookie_raw"]

def test_parse_8_column_format_line2_json_cookie():
    parsed = parse_account_line(SAMPLE_8_COL_ACC_2)
    assert parsed is not None
    assert parsed["username"] == "user5760992399697"
    assert parsed["password"] == "Reg@33253VI"
    assert parsed["email"] == "robertjacksonqhhtzonw@hotmail.com"
    assert parsed["email_password"] == "7ru9t0e5t"
    assert parsed["two_factor_secret"].startswith("M.C502_BAY")
    assert parsed["session_id"] == "aeeb1f752e0cb1296f6f2c75419d4e6a"
    # verify cookie JSON
    parsed_json = json.loads(parsed["cookie_raw"])
    assert any(c["name"] == "sessionid" and c["value"] == "aeeb1f752e0cb1296f6f2c75419d4e6a" for c in parsed_json)

def test_header_line_skipped():
    header_hashed = "# ID | USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE"
    header_raw = "ID | USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE"
    assert is_header_line(header_hashed) is True
    assert is_header_line(header_raw) is True
    assert parse_account_line(header_hashed) is None
    assert parse_account_line(header_raw) is None

def test_parse_bulk_with_header_and_sample_rows():
    full_text = f"""
    # ID | USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE
    {SAMPLE_8_COL_ACC_1}
    {SAMPLE_8_COL_ACC_2}
    """
    items = parse_bulk_accounts(full_text)
    assert len(items) == 2
    assert items[0]["username"] == "user202315844786"
    assert items[0]["session_id"] == "81f7ebcc267e20d944284030acd3e146"
    assert items[1]["username"] == "user5760992399697"
    assert items[1]["session_id"] == "aeeb1f752e0cb1296f6f2c75419d4e6a"

def test_parse_8_column_missing_cookie_uses_sessionid():
    line_no_cookie = "10|user_test|Pass123!|test@domain.com|pwd123|TOKEN123|abcdef1234567890abcdef1234567890|"
    parsed = parse_account_line(line_no_cookie)
    assert parsed is not None
    assert parsed["username"] == "user_test"
    assert parsed["session_id"] == "abcdef1234567890abcdef1234567890"
    assert "sessionid=abcdef1234567890abcdef1234567890" in parsed["cookie_raw"]
