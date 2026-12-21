/** Fictional, held-out English fee-comparison controls. No real applicants or issuers. */
import { Buffer } from 'node:buffer';

export const feeCases = [
  {
    "id": "portal-is-not-fee",
    "title": "Cedar Ferry Training Bursary",
    "question": "Compare the application fee",
    "original": [
      "Application fee: Rs. 450",
      "Applications open in June",
      "Bring one identity document"
    ],
    "revised": [
      "Application portal: use the green banner",
      "Late fee: Rs. 900",
      "Bring the original identity document"
    ],
    "matches": {
      "original": [
        "Application fee: Rs. 450"
      ],
      "revised": []
    }
  },
  {
    "id": "wrong-fee-shared-line",
    "title": "Cinderwood Apprenticeship",
    "question": "Compare the application fee",
    "original": [
      "Application fee: INR 225",
      "Submit the declaration on paper",
      "Enquiries close on Wednesdays"
    ],
    "revised": [
      "Application portal accepts examination fee receipts",
      "Examination fee: INR 950",
      "Submit the declaration through the portal"
    ],
    "matches": {
      "original": [
        "Application fee: INR 225"
      ],
      "revised": []
    }
  },
  {
    "id": "exam-type-is-not-application",
    "title": "Ironlake Survey Certificate",
    "question": "Compare the examination fee",
    "original": [
      "Examination fee: INR 180",
      "Room assignments are separate",
      "Applicants must print the cover sheet"
    ],
    "revised": [
      "Exam timetable: check Monday's roster",
      "Application fee: INR 260",
      "Room assignments are separate"
    ],
    "matches": {
      "original": [
        "Examination fee: INR 180"
      ],
      "revised": []
    }
  },
  {
    "id": "late-application-is-not-regular",
    "title": "Alder House Textile Course",
    "question": "Compare the application fee",
    "original": [
      "Late application fee: Rs. 700",
      "Application fee: Rs. 400",
      "Submit a fabric sample"
    ],
    "revised": [
      "Late application fee: Rs. 800",
      "Application portal closes tonight",
      "Samples are collected upstairs"
    ],
    "matches": {
      "original": [
        "Application fee: Rs. 400"
      ],
      "revised": []
    }
  },
  {
    "id": "genuine-conflicting-rates",
    "title": "Juniper Field Volunteer Course",
    "question": "Compare the application fee",
    "original": [
      "Application fee: Rs. 410",
      "This flat rate covers all applicants",
      "Bring the receipt to orientation"
    ],
    "revised": [
      "Application fee: Rs. 640",
      "This flat rate covers all applicants",
      "Keep the receipt until orientation"
    ],
    "matches": {
      "original": [
        "Application fee: Rs. 410"
      ],
      "revised": [
        "Application fee: Rs. 640"
      ]
    }
  },
  {
    "id": "waiver-versus-charge",
    "title": "Maplehour Evening Scholarship",
    "question": "Compare the application fee",
    "original": [
      "Application fee waived for nominees",
      "Receipt copies are not required",
      "Nomination form is enclosed"
    ],
    "revised": [
      "Registration processing charge: INR 95",
      "Receipt copies are not required",
      "Nomination form is online"
    ],
    "matches": {
      "original": [
        "Application fee waived for nominees"
      ],
      "revised": [
        "Registration processing charge: INR 95"
      ]
    }
  },
  {
    "id": "different-applicant-categories",
    "title": "Northreach Skills Fellowship",
    "question": "Compare the application fee",
    "original": [
      "Application fee for general applicants: INR 300",
      "Submit a single signed form",
      "Seats subject to allocation"
    ],
    "revised": [
      "Application fee for concession applicants: INR 80",
      "Submit a single signed form",
      "Seats subject to allocation"
    ],
    "matches": {
      "original": [
        "Application fee for general applicants: INR 300"
      ],
      "revised": [
        "Application fee for concession applicants: INR 80"
      ]
    }
  },
  {
    "id": "unavailable-fee-topic",
    "title": "Larkspur Civic Workshop",
    "question": "Compare the registration fee",
    "original": [
      "Registration portal: enter your name",
      "Bring a printed application form",
      "Orientation starts in August"
    ],
    "revised": [
      "Registration portal: enter your district",
      "Application form is on paper only",
      "Orientation starts in September"
    ],
    "matches": {
      "original": [],
      "revised": []
    }
  }
];

// Fictional disclosures test quote selection, not the applicable fee or an
// inferred currency. Tests also replay these fixtures through PDF.js.
export const feeQualifierCases = [
  {
    "id": "fee-not-stated-before-label",
    "title": "Fictional Rose Admission Circle",
    "question": "Compare the application fee",
    "original": [
      "The notice does not disclose the application fee"
    ],
    "revised": [
      "Application fee: INR 380"
    ],
    "matches": {
      "original": [],
      "revised": [
        "Application fee: INR 380"
      ]
    }
  },
  {
    "id": "fee-not-stated-does-not-remove-explicit-waiver",
    "title": "Fictional Tamarind Admission Circle",
    "question": "Compare the registration charge",
    "original": [
      "Application fee waived for returning members"
    ],
    "revised": [
      "Registration charge details are not published"
    ],
    "matches": {
      "original": [
        "Application fee waived for returning members"
      ],
      "revised": []
    }
  },
  {
    "id": "named-us-dollars-keep-explicit-currency",
    "title": "Fictional North Harbour Workshop",
    "question": "Compare the application fee in US dollars",
    "original": [
      "Application fee: CAD 30",
      "Application fee: US$ 20"
    ],
    "revised": [
      "Application fee: USD 25",
      "Application fee: AUD 52"
    ],
    "matches": {
      "original": [
        "Application fee: US$ 20"
      ],
      "revised": [
        "Application fee: USD 25"
      ]
    }
  },
  {
    "id": "currency-cannot-cross-explicit-fee-label",
    "title": "Fictional Cedarmere Workshop",
    "question": "Compare the application fee in USD",
    "original": [
      "Application fee: CAD 40; examination fee: USD 90"
    ],
    "revised": [
      "Application fee: USD 30"
    ],
    "matches": {
      "original": [],
      "revised": [
        "Application fee: USD 30"
      ]
    }
  },
  {
    "id": "overseas-and-international-labels-match",
    "title": "Fictional Spring Training Workshop",
    "question": "Compare the application fee for overseas applicants",
    "original": [
      "Application fee for domestic applicants: INR 20",
      "International applicants: Application fee: INR 70"
    ],
    "revised": [
      "Application fee for overseas applicants: INR 80",
      "Application fee for domestic applicants: INR 30"
    ],
    "matches": {
      "original": [
        "International applicants: Application fee: INR 70"
      ],
      "revised": [
        "Application fee for overseas applicants: INR 80"
      ]
    }
  },
  {
    "id": "group-cannot-cross-administrative-clause",
    "title": "Fictional Valley Training Workshop",
    "question": "Compare the application fee for domestic applicants",
    "original": [
      "Application fee: INR 45; domestic applicants need a separate form"
    ],
    "revised": [
      "Application fee for domestic applicants: INR 90"
    ],
    "matches": {
      "original": [],
      "revised": [
        "Application fee for domestic applicants: INR 90"
      ]
    }
  },
  {
    "id": "currency-and-group-must-both-bind",
    "title": "Fictional Coast Training Workshop",
    "question": "Compare the application fee for international applicants in USD",
    "original": [
      "Application fee for overseas applicants: CAD 25",
      "Application fee for domestic applicants: USD 10",
      "Application fee for overseas applicants: USD 20"
    ],
    "revised": [
      "Application fee for international applicants: USD 35",
      "Application fee for domestic applicants: USD 15"
    ],
    "matches": {
      "original": [
        "Application fee for overseas applicants: USD 20"
      ],
      "revised": [
        "Application fee for international applicants: USD 35"
      ]
    }
  },
  {
    "id": "bare-dollar-does-not-establish-usd",
    "title": "Fictional Green Training Workshop",
    "question": "Compare the application fee in USD",
    "original": [
      "Application fee: $19"
    ],
    "revised": [
      "Application fee: USD 22"
    ],
    "matches": {
      "original": [],
      "revised": [
        "Application fee: USD 22"
      ]
    }
  },
  {
    "id": "currency-cannot-be-borrowed-from-courier-cost",
    "title": "Fictional Pacific Training Workshop",
    "question": "Compare the application fee in USD",
    "original": [
      "Application fee: CAD 34 and courier cost: USD 4"
    ],
    "revised": [
      "Application fee: USD 25"
    ],
    "matches": {
      "original": [],
      "revised": [
        "Application fee: USD 25"
      ]
    }
  },
  {
    "id": "explicit-currency-after-the-number",
    "title": "Fictional Broadleaf Workshop",
    "question": "Compare the registration fee in Canadian dollars",
    "original": [
      "Application fee: 31 CAD"
    ],
    "revised": [
      "Registration charge: CAD 35"
    ],
    "matches": {
      "original": [
        "Application fee: 31 CAD"
      ],
      "revised": [
        "Registration charge: CAD 35"
      ]
    }
  }
];
feeQualifierCases.push(...[
  {
    "id": "group-cannot-be-borrowed-from-a-form-in-the-same-clause",
    "title": "Fictional Ridge Training Workshop",
    "question": "Compare the application fee for domestic applicants",
    "original": [
      "Application fee: INR 45 and a signed form for domestic applicants"
    ],
    "revised": [
      "Application fee: INR 90 for domestic applicants"
    ],
    "matches": {
      "original": [],
      "revised": [
        "Application fee: INR 90 for domestic applicants"
      ]
    }
  },
  {
    "id": "no-stated-fee-is-not-no-fee-required",
    "title": "Fictional Willow Training Workshop",
    "question": "Compare the application fee",
    "original": [
      "No specific application fee is stated"
    ],
    "revised": [
      "No application fee is required"
    ],
    "matches": {
      "original": [],
      "revised": [
        "No application fee is required"
      ]
    }
  }
]);
feeCases.push(...feeQualifierCases);

export function feePdf(fixture, role) {
  const lines = [fixture.title, role === 'original' ? 'Circular A' : 'Circular B', ...fixture[role]];
  const quote = text => text.replace(/[\\()]/gu, ch => '\\' + ch);
  if (!lines.every(line => /^[\x20-\x7e]+$/u.test(line))) throw new Error('Use ASCII fixture text');
  const stream = lines.map((line, i) =>
    `BT /F1 12 Tf 48 ${740 - i * 25} Td (${quote(line)}) Tj ET\n`).join('');
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
    `<< /Length ${Buffer.byteLength(stream)} >>\nstream\n${stream}endstream`,
  ];
  let body = '%PDF-1.4\n';
  const offsets = [0];
  for (const [index, object] of objects.entries()) {
    offsets.push(Buffer.byteLength(body));
    body += `${index + 1} 0 obj\n${object}\nendobj\n`;
  }
  const xref = Buffer.byteLength(body);
  return Buffer.from(body + `xref\n0 ${offsets.length}\n0000000000 65535 f \n` +
    offsets.slice(1).map(offset => `${String(offset).padStart(10, '0')} 00000 n \n`).join('') +
    `trailer\n<< /Size ${offsets.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
}
