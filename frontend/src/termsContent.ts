export type TermsSection = {
  id: string;
  title: string;
  items: string[];
};

export const TERMS_LAST_UPDATED = "December 25, 2026";
export const TERMS_OPERATOR = "GroundWorkr (operated by SargTech Group)";

export const TERMS_SECTIONS: TermsSection[] = [
  {
    id: "clients",
    title: "1. Clients",
    items: [
      "Accurate Job Details: When posting a snow removal, lawn care, or yard work job, you must provide an accurate service address, approximate area (sq ft), property conditions, and clear access instructions.",
      "Property Access & Safety: You are responsible for ensuring the contractor has safe, lawful access to the work area (including unlocked gates, cleared vehicles or obstacles, and pets kept indoors).",
      "Payment Authorization & Hold: A valid payment card on file is required to post a job. An authorization hold for the estimated total is placed on your card when you submit a job and is captured when an approved contractor accepts it.",
      "Optional Post-Job Tips: Tips are never applied to the initial job payment. After a job is completed, you may optionally add a tip as a separate charge to your card on file. Your contractor receives 100% of every tip.",
      "Photo Verification & Review: Contractors upload before and after photos for every job. You may review the completed work and photos, leave a rating, or open a dispute if work was not completed as described.",
      "Respectful Conduct: Harassment, unsafe working conditions, or attempts to circumvent platform payments with a contractor met through GroundWorkr may result in posting suspension or account termination.",
    ],
  },
  {
    id: "contractors",
    title: "2. Contractors",
    items: [
      "Independent Contractor Status: Contractors using GroundWorkr are independent service providers, not employees, agents, or partners of GroundWorkr. You control your own schedule, tools, equipment, transportation, taxes, and any required local licenses or insurance.",
      "Vetting & Identity Verification: Before accepting jobs, you must submit valid identification and experience details for review. GroundWorkr reserves the right to approve, reject, or revoke contractor access at any time.",
      "Mandatory Photo Proof: You must take and upload a clear 'before' photo prior to starting work and a clear 'after' photo upon completion. Jobs without verifiable photo proof may be ineligible for payout.",
      "Service Quality & Punctuality: Once you accept a job, you agree to complete it safely, thoroughly, and within the scheduled window. Repeated cancellations, no-shows, or poor quality work may result in removal from the platform.",
      "Payouts & Holds: Your payout for each job is shown upfront before you accept. Payouts require a connected bank account through our payment processor (Stripe). Your first cashout unlocks 7 days after your first completed job; thereafter, each completed job unlocks for cashout 24 hours after completion, subject to no open disputes.",
      "Tips (100% to Contractor): Clients may optionally add a tip after a job is completed. Tips are charged separately from the job payment, and Contractors receive 100% of all tips with zero platform commission.",
    ],
  },
  {
    id: "site-usage",
    title: "3. Site & App Usage",
    items: [
      "Account Security: You are responsible for safeguarding your login credentials and using a strong password. Never share your account or verification codes with anyone. Notify us immediately if you suspect unauthorized access.",
      "Eligibility & Accuracy: You must be at least 18 years old and provide truthful registration, contact, and billing information. Creating duplicate accounts to abuse promotions or bypass suspensions is prohibited.",
      "Prohibited Activities: You may not scrape, reverse-engineer, disrupt, or misuse the GroundWorkr website, mobile app, APIs, or messaging system, nor upload unlawful, fraudulent, or unrelated images.",
      "Content License: By uploading job photos, profile details, or chat messages, you grant GroundWorkr a limited license to store and display that content to provide the service, verify work, and resolve disputes.",
      "Platform Role & Liability: GroundWorkr provides a technology marketplace connecting Clients and independent Contractors. To the maximum extent permitted by law, GroundWorkr is not liable for indirect, incidental, or consequential damages, property damage, or personal injury arising from services performed by independent Contractors.",
    ],
  },
  {
    id: "refunds-promos",
    title: "4. Refunds & Promos",
    items: [
      "Cancellations & 30-Minute Free Window: If no contractor accepts your callout, or if you cancel within 30 minutes of scheduling, you receive a full return and your pre-authorization hold is released or refunded in full.",
      "Cancellations After 30 Minutes (Accepted Callouts): If a contractor has accepted your callout and you cancel more than 30 minutes after scheduling, a cancellation fee applies to compensate for reserved time and dispatch (subject to platform admin override or waiver in exceptional circumstances), and the remaining balance is refunded to your card.",
      "Refund Processing: Approved refunds are returned to the original payment method. Processing times depend on your card issuer (typically 5–10 business days).",
      "Loyalty & Referral Promos: Loyalty discounts, welcome offers, and neighbour referral credits apply automatically to eligible jobs as displayed at checkout. Cancelled or refunded jobs do not count toward loyalty milestones.",
      "Promo Restrictions: Promotional discounts have no cash value, are non-transferable, cannot be combined unless explicitly stated, and may be modified, expired, or revoked if fraud, self-referral, or duplicate-account abuse is detected.",
      "Tips Are Non-Refundable: Because tips are voluntary gratuities added after job completion and paid 100% to the contractor, tips are final and non-refundable once charged.",
    ],
  },
  {
    id: "surge-pricing",
    title: "5. Surge Pricing",
    items: [
      "When Surge Applies: During severe winter storms, heavy snowfall events, or periods of unusually high demand and limited contractor availability, temporary surge pricing may be activated automatically or manually on snow and seasonal services.",
      "Upfront Transparency: Whenever surge pricing is active, it is clearly included in the estimated total shown to the Client before the job is posted. You will never be silently billed surge pricing after booking.",
      "Rate Lock: Once a job is posted and accepted, the agreed price (including any active surge at the time of posting) is locked in unless both parties approve a separate on-site price adjustment.",
    ],
  },
  {
    id: "extra-charges",
    title: "6. Extra Charges & Price Adjustments",
    items: [
      "Property Condition Extras: Difficult site conditions selected at booking — such as heavy or wet snow, packed ice, steep driveways or slopes, overgrown lawns, or restricted access — carry additional upfront charges reflected in your estimate.",
      "On-Site Price Adjustments: If a contractor arrives and finds the actual property size, snow depth, ice buildup, or yard condition is materially different from what was described in the job listing, the contractor may submit a revised price proposal with a written explanation.",
      "Client Approval Required: No extra charge is ever billed automatically without your consent. Clients must explicitly review and approve any proposed price adjustment in the app. If approved, only the difference is charged (or refunded if lower). If declined, the job remains at the original agreed price or may be cancelled/reviewed under our dispute policy.",
      "Payment & Chargeback Fees: Unfounded chargebacks or reversed payments for completed, photo-verified jobs may result in account suspension and collection of the unpaid balance.",
    ],
  },
];
