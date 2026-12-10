"""Desk-style rule texts (Rule Language 1.7 conventions) with their exact compiled rules.

Run: python -m tests.parser_corpus   -> reports parsed-correct / declined (None) / WRONG.
WRONG is the dangerous outcome; None just falls back to a model.
"""
import json
import sys


def L(f, op, v):
    return {"fact": f, "op": op, "value": v}


def R(when, d, r, stop, freeze=False):
    return {"when": when, "then": {"decision": d, "reason": r, "freeze": freeze}, "stop": stop}


CORPUS = [
    ("If the same card has been used for 3 or more card payments in the 5 minutes before this one, and each of those is part of a burst where the account's card payments of at most 100 Taka in the 10 minutes before this one number at least 2, decline it as card testing, and don't check any further rules.",
     None),  # deliberately convoluted: acceptable to decline
    ("If this card was used for 3 or more card payments in the 5 minutes before this one, decline it as card testing and keep checking the rest.",
     R(L("f.card_cnt_5m", "gte", 3), "DECLINE", "CARD_TESTING", False)),
    ("Hold it for the analysts as card testing when this card made at least 2 card payments of 100 Taka or less in the 10 minutes before this one. Keep checking the rest.",
     R(L("f.small_card_10m", "gte", 2), "HOLD", "CARD_TESTING", False)),
    ("If the amount is more than 20000 Taka and the customer is elderly, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     R({"all": [L("event.amount", "gt", 20000), L("event.customer.segment", "eq", "ELDERLY")]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If the memo contains any of these, ignoring case: \"lottery\", \"prize\", \"পুরস্কার\", then decline it as a social engineering scam and don't check any further rules.",
     R(L("event.memo", "contains_any", ["lottery", "prize", "পুরস্কার"]), "DECLINE", "SOCIAL_ENGINEERING_SCAM", True)),
    ("If the customer was last active 365 days ago or more, and the amount is at least 30000 Taka, decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
     None),  # "last active 365 days ago" -> last_active_days gte 365; acceptable either way
    ("If the number of days since the customer was last active is 365 or more, and the amount is at least 30000 Taka, decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
     R({"all": [L("event.customer.last_active_days", "gte", 365), L("event.amount", "gte", 30000)]}, "DECLINE", "DORMANT_REACTIVATION", True, True)),
    ("Approve it with no fraud reason when the payee's bank is \"Byte City Bank\". Once that matches, don't check any further rules.",
     R(L("event.counterparty.bank", "eq", "Byte City Bank"), "APPROVE", "NONE", True)),
    ("If 3 or more different accounts sent transfers to this payee account in the 15 minutes before this event, counting this one, hold it for the analysts as mule activity, and keep checking the rest.",
     R(L("f.senders_15m", "gte", 3), "HOLD", "MULE_ACTIVITY", False)),
    ("If the number of different accounts that sent transfers to this payee account in the 60 minutes before this one is 4 or more, decline it as mule activity and keep checking the rest.",
     R(L("f.payers_60m", "gte", 4), "DECLINE", "MULE_ACTIVITY", False)),
    ("If the number of different accounts that sent transfers to this payee account in the 60 minutes before this event, including this one, is 4 or more, decline it as mule activity and keep checking the rest.",
     R(L("f.senders_to_cp_60m", "gte", 4), "DECLINE", "MULE_ACTIVITY", False)),
    ("If the account made 2 or more MFS cash-outs in the 10 minutes before this one, and the amount is 5000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.",
     R({"all": [L("f.cashouts_10m", "gte", 2), L("event.amount", "gte", 5000)]}, "HOLD", "MULE_ACTIVITY", False)),
    ("If the number of different MFS agents among the account's MFS cash-outs in the 90 minutes before this event, including this one, is 3 or more, decline it as mule activity, freeze the account, and don't check any further rules.",
     R(L("f.agents_90m", "gte", 3), "DECLINE", "MULE_ACTIVITY", True, True)),
    ("If the total of the account's outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 60 minutes before this one is more than 100000 Taka, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(L("f.out_sum_60m", "gt", 100000), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the total of the account's outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 30 minutes before this event, including this one, is at least 60000 Taka, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(L("f.out_sum_30m_inc", "gte", 60000), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("Decline it as an account takeover when both the customer's latest password reset was 30 minutes ago or less and the method of the customer's latest password reset is \"CALL_CENTER\". Keep checking the rest.",
     R({"all": [L("f.mins_since_reset", "lte", 30), L("f.last_reset_method", "eq", "CALL_CENTER")]}, "DECLINE", "ACCOUNT_TAKEOVER", False)),
    ("If the customer changed device 20 minutes ago or less, and the amount is 40 percent of their monthly average or more, hold it for the analysts as an account takeover, and keep checking the rest.",
     None),
    ("If the customer's latest device change was 20 minutes ago or less, and the amount as a percentage of the customer's average monthly outgoing amount is 40 or more, hold it for the analysts as an account takeover, and keep checking the rest.",
     R({"all": [L("f.mins_since_device_change", "lte", 20), L("txn.amount_pct_of_monthly_avg", "gte", 40)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If it is not the case that the transfer is sent by RTGS, and the amount is 500000 Taka or more, hold it for the analysts with no fraud reason, and keep checking the rest.",
     R({"all": [{"not": L("event.rail", "eq", "RTGS")}, L("event.amount", "gte", 500000)]}, "HOLD", "NONE", False)),
    ("If the rail is none of \"RTGS\", and the amount is 500000 Taka or more, hold it for the analysts with no fraud reason, and keep checking the rest.",
     R({"all": [L("event.rail", "not_in", ["RTGS"]), L("event.amount", "gte", 500000)]}, "HOLD", "NONE", False)),
    ("If the merchant's country is none of these: \"BD\", and the card was used online, decline it as card testing, and keep checking the rest.",
     R({"all": [L("event.merchant.country", "not_in", ["BD"]), L("event.entry_mode", "eq", "ONLINE")]}, "DECLINE", "CARD_TESTING", False)),
    ("If the payee has been confirmed by the analysts as a fraudster, decline it as mule activity, freeze the account, and don't check any further rules.",
     R(L("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", True, True)),
    ("If whether the payee is new equals the number 1, decline it with no fraud reason and keep checking the rest.",
     R(L("counterparty.is_new", "eq", 1), "DECLINE", "NONE", False)),
    ("If the amount equals the string \"7000\", hold it with no fraud reason, and keep checking the rest.",
     R(L("event.amount", "eq", "7000"), "HOLD", "NONE", False)),
    ("If the memo is missing or null, and the amount is at least 10000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     R({"all": [L("event.memo", "is_missing", None), L("event.amount", "gte", 10000)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If the merchant's category is one of an empty list of values, which is never true, decline it as card testing and keep checking the rest.",
     R(L("event.merchant.category", "in", []), "DECLINE", "CARD_TESTING", False)),
    ("If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and keep checking the rest.",
     R({"all": []}, "APPROVE", "NONE", False)),
    ("If the customer has failed to log in 3 or more times in the 30 minutes before this event, decline it as an account takeover and keep checking the rest.",
     R(L("f.failed_logins_30m", "gte", 3), "DECLINE", "ACCOUNT_TAKEOVER", False)),
    ("If this device had 3 or more failed logins in the 30 minutes before this event, decline it as an account takeover and keep checking the rest.",
     R(L("f.dev_fail_30m", "gte", 3), "DECLINE", "ACCOUNT_TAKEOVER", False)),
    ("If the customer has failed to log in 2 or more times in the 25 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(L("f.failed_25m", "gte", 2), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the customer has failed to log in 2 or more times in the 40 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(L("undefined.count_login_40m", "gte", 2), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the customer's risk score is 80 or more, decline it as an account takeover and keep checking the rest.",
     None),  # undefined fact: the model path should produce undefined.*; parser may decline
    ("If the largest amount among this card's card payments in the 120 minutes before this event, including this one, is at least 20000 Taka, hold it for the analysts as card testing, and keep checking the rest.",
     R(L("f.card_max_120m", "gte", 20000), "HOLD", "CARD_TESTING", False)),
    ("If the largest amount among the account's transfers in the 60 minutes before this one is less than 1000 Taka, and the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.",
     R({"all": [L("f.tr_max_60m", "lt", 1000), L("event.amount", "gte", 50000)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the memo of the account's latest earlier transfer is \"loan\", decline it as a social engineering scam and keep checking the rest.",
     R(L("f.last_memo", "eq", "loan"), "DECLINE", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If the hour on a clock in Dhaka when the event happened is 1 or more, and the hour is 4 or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     R({"all": [L("txn.hour", "gte", 1), L("txn.hour", "lte", 4)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the event was made outside the customer's usual city or district, and the amount is at least 25000 Taka, hold it for the analysts as an account takeover, and keep checking the rest.",
     R({"all": [L("txn.geo_is_home", "eq", False), L("event.amount", "gte", 25000)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the customer added this payee as a beneficiary 10 minutes ago or less, and the amount is 20000 Taka or more, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     R({"all": [L("counterparty.mins_since_beneficiary_add", "lte", 10), L("event.amount", "gte", 20000)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If the customer first paid this payee 2 days ago or less, and the amount is at least 30000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     R({"all": [L("counterparty.first_seen_days", "lte", 2), L("event.amount", "gte", 30000)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If what the customer could still spend before this event is less than 5000 Taka, hold it with no fraud reason and keep checking the rest.",
     R(L("account.balance", "lt", 5000), "HOLD", "NONE", False)),
    ("If any one of these: the amount is 90000 Taka or more, the customer is a student, or the rail is \"INTERNAL\", hold it for the analysts with no fraud reason and keep checking the rest.",
     R({"any": [L("event.amount", "gte", 90000), L("event.customer.segment", "eq", "STUDENT"), L("event.rail", "eq", "INTERNAL")]}, "HOLD", "NONE", False)),
    ("Decline it as mule activity when all of these hold: the account made 2 or more MFS cash-outs in the 10 minutes before this one, the customer is aged 60 or more, and either the amount is at least 8000 Taka or the memo contains any of these, ignoring case: \"urgent\". Don't check any further rules.",
     R({"all": [L("f.cashouts_10m", "gte", 2), L("event.customer.age_band", "eq", "60+"),
                {"any": [L("event.amount", "gte", 8000), L("event.memo", "contains_any", ["urgent"])]}]},
       "DECLINE", "MULE_ACTIVITY", True)),
    ("If the number of different customers who logged in or made transfers from this device in the 60 minutes before this one is 3 or more, decline it as an account takeover and keep checking the rest.",
     R(L("f.dev_people_60m", "gte", 3), "DECLINE", "ACCOUNT_TAKEOVER", False)),
    ("If the number of different devices the customer logged in from in the 60 minutes before this one is 3 or more, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(L("f.devices_60m", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the account sent transfers to payees it had never paid before adding up to 50000 Taka or more in the 90 minutes before this one, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(L("f.out_new_sum_90m", "gte", 50000), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the customer's average monthly outgoing amount is 0, and the amount is more than 1000 Taka, hold it for the analysts as a dormant reactivation, and keep checking the rest.",
     R({"all": [L("event.customer.avg_monthly_out", "eq", 0), L("event.amount", "gt", 1000)]}, "HOLD", "DORMANT_REACTIVATION", False)),
    ("If the payee's name is something other than \"Rakib Traders\", approve it with no fraud reason, and keep checking the rest.",
     R(L("event.counterparty.name", "neq", "Rakib Traders"), "APPROVE", "NONE", False)),
    ("If the account made 1 or more bill payments in the 20 minutes before this one, and the biller category is \"GAS\", approve it with no fraud reason and keep checking the rest.",
     R({"all": [L("f.bills_20m", "gte", 1), L("event.biller_category", "eq", "GAS")]}, "APPROVE", "NONE", False)),
    ("If the customer made 2 or more MFS cash-outs in the 60 minutes before this one, hold it for the analysts as mule activity, and keep checking the rest.",
     R(L("f.cash_count_60m", "gte", 2), "HOLD", "MULE_ACTIVITY", False)),
    ("If it is not the case that both the customer is salaried and the amount is 10000 Taka or less, hold it with no fraud reason and keep checking the rest.",
     R({"not": {"all": [L("event.customer.segment", "eq", "SALARIED"), L("event.amount", "lte", 10000)]}}, "HOLD", "NONE", False)),
    ("If the customer's last successful login was 5 minutes ago or less, approve it with no fraud reason, and don't check any further rules.",
     R(L("f.mins_since_login", "lte", 5), "APPROVE", "NONE", True)),
    ("If the account's latest outgoing payment (a transfer, MFS cash-out, card payment or bill payment) was 2 minutes ago or less, hold it with no fraud reason and keep checking the rest.",
     R(L("f.mins_since_out", "lte", 2), "HOLD", "NONE", False)),
]


def main():
    from app.parser import parse_rule
    ok = declined = wrong = 0
    for text, exp in CORPUS:
        got = parse_rule(text)
        if got is None:
            declined += 1
            print(f"NONE  {text[:110]}")
        elif exp is None or got == exp:
            ok += 1
        else:
            wrong += 1
            print(f"WRONG {text[:110]}\n   got  {json.dumps(got)}\n   want {json.dumps(exp)}")
    print(f"\nparsed correctly: {ok}, declined: {declined}, WRONG: {wrong} of {len(CORPUS)}")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
