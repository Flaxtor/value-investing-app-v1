package com.aiva.mobile;

final class AnnualFinancials {
	final String periodEnd;
	Double revenue;
	Double netProfit;
	Double eps;
	Double dividendsPayoutPct;
	Double interest;
	Double equityCapital;
	Double reserves;
	Double borrowings;
	Double totalAssets;
	Double fixedAssets;
	Double operatingCashFlow;
	Double freeCashFlow;

	AnnualFinancials(String periodEnd) {
		this.periodEnd = periodEnd;
	}

	Double totalEquity() {
		return equityCapital == null || reserves == null ? null : equityCapital + reserves;
	}
}
