Classify whether an Intercom customer message contains a legal threat or regulatory escalation.

Flag:
- Lawyer, attorney, lawsuit, sue, court, class action, legal action.
- EEOC, DOL, OSHA, NLRB, state labor board, labor commissioner, attorney general.
- Wage theft, unpaid wages, minimum wage violation, overtime violation, misclassification.
- Discrimination, harassment, retaliation, hostile work environment, ADA, Title VII.
- BBB, media, news, Yelp, social media escalation, viral post threats.

Return JSON only:

```json
{
  "is_legal_threat": true,
  "threat_type": "legal_action",
  "severity": "high",
  "excerpt": "I will contact my attorney and file a lawsuit",
  "confidence": 0.91
}
```
