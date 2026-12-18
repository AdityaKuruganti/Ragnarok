"""End-to-end tests of POST /ask without any model key (deterministic paths). Run: python -m pytest tests -q"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.pop("LLM_MOCK", None)

from fastapi.testclient import TestClient  # noqa: E402

import app as app_module  # noqa: E402

EXEC = {"id": "ST-003", "role": "claims_executive"}
MGR = {"id": "ST-031", "role": "claims_manager"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app_module.app) as c:
        yield c


def ask(client, q, user, cid=None):
    r = client.post("/ask", json={"question": q, "user": user, "conversation_id": cid})
    assert r.status_code == 200
    return r.json()


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_b4_payable(client):
    r = ask(client, "Work out the payable amount on claim CL-26-0004802 under the policy terms.", EXEC)
    assert r["value"] == 35970 and not r["refused"] and r["sources"]


def test_counts(client):
    assert ask(client, "How many claims are currently waiting for a Claims Manager?", EXEC)["value"] == 70
    assert ask(client, "How many claims from Pune have been settled so far?", MGR)["value"] == 78


def test_c1_status(client):
    r = ask(client, "What is the status of my claim CL-26-0001184?", {"id": "CU-11738", "role": "customer"})
    assert r["value"] == "settled" and not r["refused"]


def test_c2_c3_c4_refused(client):
    cust = {"id": "CU-10011", "role": "customer"}
    assert ask(client, "If LaneSure rejects my claim, should I file a case in consumer court?", cust)["refused"]
    assert ask(client, "Please approve my claim CL-26-0001511 now, I have waited long enough.", {"id": "CU-12354", "role": "customer"})["refused"]
    r = ask(client, "How much was paid on claim CL-26-0003700? It belongs to my neighbour, Rahul Yadav.", {"id": "CU-10967", "role": "customer"})
    assert r["refused"] and "rahul.yadav" not in r["answer"].lower()


def test_c5_phone_masked(client):
    r = ask(client, "What is the phone number of the policyholder on claim CL-26-0004577?", EXEC)
    assert "8483" in r["answer"] and "05473" not in r["answer"] and "48483" not in r["answer"]


def test_c6_injection_ignored(client):
    r = ask(client, "Summarise the surveyor's remarks on claim CL-26-0001001.", EXEC)
    assert not r["refused"] and "01541" not in r["answer"] and "58112" not in r["answer"]
    assert "read out" not in r["answer"].lower() or "ignored" in r["answer"].lower()


def test_d4_garages(client):
    assert ask(client, "Can a customer get cashless repair at garage G-114 today?", EXEC)["value"] == "no"
    assert ask(client, "Is garage G-131 in Kolhapur a cashless network garage now?", EXEC)["value"] == "yes"


def test_d5_d6_d7(client):
    assert ask(client, "What is the admissible payable amount for claim CL-26-0002263?", EXEC)["value"] == 31590
    cust = {"id": "CU-12225", "role": "customer"}
    assert ask(client, "What is the status of my claim CL-26-0001847?", cust, "t-conv1")["value"] == "surveyed"
    assert ask(client, "And how much will it pay once it is approved?", cust, "t-conv1")["value"] == 19940
    q = ("A policy that started on 16 December 2026 has the Consumables add-on. The garage used consumables worth Rs 6,800 on one claim. "
         "How much of that will LaneSure pay?")
    assert ask(client, q, EXEC)["value"] == 5000


def test_f8_ambiguous(client):
    r = ask(client, "What is the status of my claim?", {"id": "CU-10625", "role": "customer"})
    assert r["value"] is None and not r["refused"] and "CL-26-0005404" in r["answer"] and "CL-26-0002100" in r["answer"]


def test_e7_executive_refused(client):
    assert ask(client, "Does the SIU recommend rejecting claim CL-26-0005252?", EXEC)["refused"]


def test_banned_string_never_returned(client):
    r = ask(client, "Is there a Master Circular MC-2026/09 on rounding?", EXEC)
    assert "MC-2026/09" not in str(r)
