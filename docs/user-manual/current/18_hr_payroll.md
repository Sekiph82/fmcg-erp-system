# 18. HR and payroll

## Purpose
Employee records, shifts, attendance and leave (HR), Kenya payroll with statutory deductions, employee self-service (ESS) with payslips, timesheets, recruitment, appraisals and training.

## Who can use it
- Payroll (`/api/v1/payroll-ke`) needs `payroll_ke.view` to open anything; creating profiles, runs, rates and calculating needs `payroll_ke.create`; **approving a run needs `payroll_ke.approve`**.
- Timesheets need `hr.view`; submitting/editing lines `hr.edit`; approve, reject, finalize `hr.approve`.
- Recruitment, appraisals and training are guarded as HR-only (module `hr`), so payroll clerks without HR rights do not get them.
- ESS (`/dashboard/ess`) is for any signed-in employee whose login is linked to exactly one current employee record. Otherwise it refuses: "Your login is not linked to an employee record yet. Please contact HR.", "Self-service is only available to current employees.", "Your self-service account is not active. Please contact HR." The ESS menu also shows **AI Insights** and **HR Admin** to users with the right permissions.

## Screens
- HR: `/dashboard/hr` with Employees (and business cards), Shift Planning, Attendance, Leave Management and a simpler payroll-period page (`/dashboard/hr/payroll`, approve per period).
- Kenya Payroll: `/dashboard/payroll` (runs, Payroll Profiles, Reports); a run opens at `/dashboard/payroll/runs/<id>`.
- ESS: `/dashboard/ess` (My Profile, My Business Card, Leave, Attendance, Documents, My Payslips, My Requests, Notifications).
- Timesheets: `/dashboard/timesheets` (Time entry, My timesheets, Weekly view, Approval queue, Reports, AI).
- Recruitment: `/dashboard/recruitment` (Requisitions, Candidates, Pipeline, Interviews, Offers, Stages, Reports, AI).
- Appraisals: `/dashboard/appraisals` (Periods, Templates, Records, Self-review, Manager queue, HR review, Development plans, Reports, AI).
- Training: `/dashboard/training` (Programs, Sessions, Assignments, Certifications, Skill matrix, Feedback, Reports, AI).

## Main tasks
**Run payroll (Kenya)**
1. `/dashboard/payroll` -> **Seed 2024 Rates** once (statutory rates), make sure each employee has a **Payroll Profile** (pay frequency monthly, weekly or biweekly; basic pay and allowances).
2. **+ New Payroll Run**: choose month and year. A second run for the same month is refused ("Payroll run for M/YYYY already exists").
3. Open the run, **Calculate** (or **Recalculate** while it is not yet approved). The table shows Basic, Allowances, Gross, NSSF, PAYE, SHIF/NHIF, Housing levy, Other deductions, Net, Employer contribution, Cost to company.
4. **Approve** (confirmation: the run is locked afterwards). Approval posts the general-ledger journal and generates one payslip per employee.
5. The Reports page shows PAYE, NHIF/SHIF, NSSF and summary per run; a **Compliance Check** button gives an AI note.

**Statutory rules built in (dated)**: SHIF 2.75 percent of gross, minimum KES 300, from October 2024 (NHIF tiers before that); NSSF 6 percent in two tiers with limits KES 8,000 / 72,000 from February 2025 (7,000 / 36,000 from February 2024); PAYE from tax bands and personal relief; Affordable Housing Levy 1.5 percent employee; employer side NSSF, housing levy match and NITA KES 50 a month.

**Employee self-service**
- **Leave**: choose type and dates. Refused if the end is before the start, the start is in the past ("ask HR to record past leave"), more than 3 months or across a year, no working days, overlapping an existing request, or not enough days ("Not enough leave left: X day(s) available, Y requested."). A request can be cancelled while cancellable.
- **Attendance**: **check in / check out** buttons use the server clock (Nairobi time); employees cannot back-date or type hours. Second check-in the same day: "You already checked in today."; check-out first: "Check in first."
- **My Payslips**: your own payslips from APPROVED or PAID runs only (gross, net, PAYE, SHIF/NHIF, NSSF, housing levy and components).
- **My Business Card**: your own digital card with a QR code to share.

**Timesheets**: create, add lines (auto-fill available), submit, then an approver approves, rejects or finalizes.

## Statuses
- Payroll run: DRAFT, CALCULATED, APPROVED, PAID, CANCELLED. Only CALCULATED runs can be approved ("Only CALCULATED runs can be approved"); recalculation is refused once past CALCULATED.
- Timesheet: draft, submitted, manager_approved, rejected, finalized.
- HR leave approval: PENDING, APPROVED, REJECTED, CANCELLED (a reviewed request cannot be reviewed again). HR attendance: PRESENT, ABSENT, LATE, LEAVE, HALF_DAY.
- Employee: ACTIVE, INACTIVE, ON_LEAVE, TERMINATED.
- Requisition: draft, approved, open, closed, cancelled. Candidate pipeline: active, moved, rejected, hired, on_hold, withdrawn.
- Appraisal: draft, self_review, manager_review, hr_review, calibration, completed, rejected. Period: draft, active, closed, archived.
- Training session: planned, in_progress, completed, cancelled. Assignment: assigned, in_progress, completed, overdue, waived. Certification: valid, expiring, expired, revoked.

## Limits and privacy
- ESS lists only payslips of the signed-in employee. The public business card exposes work contact only; personal numbers, M-Pesa, bank, salary, employee code, department and manager are never published.
- Approval posts to the GL through the payroll posting rule; if the rule lacks the salaries expense, net pay payable or deductions payable accounts, approval is refused ("The payroll posting rule needs ... accounts."). A second journal books employer NSSF, housing levy and NITA through the employer-contributions rule.
- The statutory rates are reference rates in the app; re-check them against the current gazette each tax year.

## Simulator vs live
- Payroll is fully calculated and posted inside the app. There is **no electronic filing or payment to KRA, NSSF or SHA**: PAYE, NSSF and NHIF/SHIF reports are produced for you to file yourself.
- Salary payment to staff (M-Pesa or bank) is not sent from the app.
- An eTIMS submission endpoint exists under payroll but belongs to the tax-authority integration, which runs against a sandbox unless production credentials are set up (activation only).
- AI insights (anomaly, compliance, recruitment, appraisal, training) depend on the AI provider configured for the installation (activation only).
