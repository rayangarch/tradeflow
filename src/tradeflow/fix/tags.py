"""FIX 4.4 tags used by TradeFlow. See docs/fix_confirmations.md for the full field mapping."""

from __future__ import annotations

SOH = "\x01"
BEGIN_STRING = "FIX.4.4"

# Header / trailer
BeginString = 8
BodyLength = 9
MsgType = 35
SenderCompID = 49
TargetCompID = 56
MsgSeqNum = 34
SendingTime = 52
CheckSum = 10

# Trade capture
Account = 1
AvgPx = 6
Currency = 15
ExecID = 17
SecurityIDSource = 22
LastPx = 31
LastQty = 32
OrderID = 37
SecurityID = 48
Side = 54
Symbol = 55
Text = 58
SettlDate = 64
TradeDate = 75
NetMoney = 118
AccruedInterestAmt = 159
SecurityType = 167
Spread = 218
CouponRate = 223
GrossTradeAmt = 381
PartyIDSource = 447
PartyID = 448
PartyRole = 452
NoPartyIDs = 453
TradeReportTransType = 487
MaturityDate = 541
NoSides = 552
TradeReportID = 571
TradeReportRefID = 572
BenchmarkSecurityID = 699
TradeReportRejectReason = 751
TradeReportType = 856
StartDate = 916
EndDate = 917
TrdRptStatus = 939

TAG_NAMES: dict[int, str] = {
    value: name
    for name, value in dict(globals()).items()
    if isinstance(value, int) and not name.startswith("_")
}

# Enumerations
MSG_TRADE_CAPTURE_REPORT = "AE"
MSG_TRADE_CAPTURE_REPORT_ACK = "AR"

TRANS_NEW = "0"
TRANS_CANCEL = "1"
TRANS_REPLACE = "2"

SIDE_BUY = "1"
SIDE_SELL = "2"

SECURITY_ID_ISIN = "4"
PARTY_ID_LEI = "N"
PARTY_ID_PROPRIETARY = "D"
PARTY_ROLE_EXECUTING_FIRM = "1"
PARTY_ROLE_CONTRA_FIRM = "17"

TRD_RPT_STATUS_ACCEPTED = "0"
TRD_RPT_STATUS_REJECTED = "1"

SECURITY_TYPES = {"EQUITY": "CS", "BOND": "CORP", "IRS": "IRS"}
