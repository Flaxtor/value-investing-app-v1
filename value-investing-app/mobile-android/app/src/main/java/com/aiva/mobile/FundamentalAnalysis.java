package com.aiva.mobile;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

final class FundamentalAnalysis {
	static final class Ratio {
		final String name;
		final String value;
		final String definition;
		Ratio(String name, String value, String definition) {
			this.name = name;
			this.value = value;
			this.definition = definition;
		}
	}

	static final class Principle {
		final String name;
		final Double score;
		final double coverage;
		final String details;
		Principle(String name, Double score, double coverage, String details) {
			this.name = name;
			this.score = score;
			this.coverage = coverage;
			this.details = details;
		}
	}

	private static final class Factor {
		final String name;
		final double weight;
		final Double score;
		Factor(String name, double weight, Double score) {
			this.name = name;
			this.weight = weight;
			this.score = score;
		}
	}

	private FundamentalAnalysis() { }

	static List<Ratio> ratios(FundamentalData data, double price) {
		AnnualFinancials latest = latest(data);
		if (latest == null) return Collections.emptyList();
		Double equity = latest.totalEquity();
		Double debtEquity = ratio(latest.borrowings, equity);
		Double assetsDebt = ratio(latest.totalAssets, latest.borrowings);
		Double proprietary = percent(equity, latest.totalAssets);
		Double netMargin = percent(latest.netProfit, latest.revenue);
		Double workingCapital = null;
		Double fixedTurnover = ratio(latest.revenue, latest.fixedAssets);
		Double netAssetsTurnover = null;
		Double pe = positive(data.priceEarnings) ? data.priceEarnings
				: ratio(price, latest.eps);
		Double pb = positive(data.bookValue) ? ratio(price, data.bookValue) : null;
		Double roe = positive(data.returnOnEquityPct) ? data.returnOnEquityPct
				: percent(latest.netProfit, equity);
		ArrayList<Ratio> rows = new ArrayList<>();
		rows.add(new Ratio("Current ratio", "Unavailable", "Current assets / current liabilities — not reported in this source."));
		rows.add(new Ratio("Quick ratio", "Unavailable", "Liquid current assets / current liabilities — not reported in this source."));
		rows.add(new Ratio("Debt / equity", display(debtEquity, "x"), "Reported borrowings / total equity; balance sheet, " + latest.periodEnd + "."));
		rows.add(new Ratio("Assets / debt", display(assetsDebt, "x"), "Total assets / reported borrowings."));
		rows.add(new Ratio("Proprietary ratio", displayPercent(proprietary), "Shareholders' equity / total assets."));
		rows.add(new Ratio("Gross profit margin", "Unavailable", "Gross profit is not separately reported by this source."));
		rows.add(new Ratio("Net profit margin", displayPercent(netMargin), "Annual net profit / sales."));
		rows.add(new Ratio("Working capital turnover", workingCapital == null ? "Unavailable" : display(workingCapital, "x"), "Current assets and current liabilities are not reported in this source."));
		rows.add(new Ratio("Fixed assets turnover", display(fixedTurnover, "x"), "Annual sales / reported fixed assets."));
		rows.add(new Ratio("Net assets turnover", netAssetsTurnover == null ? "Unavailable" : display(netAssetsTurnover, "x"), "Current liabilities are not reported in this source."));
		rows.add(new Ratio("P/E (provider reported)", display(pe, "x"), "Provider-reported stock P/E; updated with the Screener financial-data refresh."));
		rows.add(new Ratio("P/B (price / book per share)", display(pb, "x"), "Current quote / provider-reported book value per share."));
		rows.add(new Ratio("ROE (provider reported)", displayPercent(roe), "Provider-reported return on equity."));
		rows.add(new Ratio("ROCE (provider reported)", displayPercent(data.returnOnCapitalPct), "Provider-reported return on capital employed."));
		rows.add(new Ratio("Dividend yield", displayPercent(data.dividendYieldPct), "Provider-reported trailing dividend yield."));
		return rows;
	}

	static List<Principle> principles(FundamentalData data, double price,
									  TechnicalAnalysis technical, String sector) {
		AnnualFinancials latest = latest(data);
		if (latest == null) return Collections.emptyList();
		Double pe = positive(data.priceEarnings) ? data.priceEarnings : ratio(price, latest.eps);
		Double pb = positive(data.bookValue) ? ratio(price, data.bookValue) : null;
		Double roe = positive(data.returnOnEquityPct) ? data.returnOnEquityPct
				: percent(latest.netProfit, latest.totalEquity());
		Double debtEquity = ratio(latest.borrowings, latest.totalEquity());
		Double cashConversion = ratio(latest.operatingCashFlow, latest.netProfit);
		Double fcfMargin = percent(latest.freeCashFlow, latest.revenue);
		Double revenueGrowth = cagr(data.annual, true);
		Double epsGrowth = cagr(data.annual, false);
		Double payout = latest.dividendsPayoutPct;
		Double dividendYield = data.dividendYieldPct;
		Double drawdown = technical == null ? null : technical.drawdownPct;
		Double peScore = metric(pe, new double[][]{{5,95},{12,90},{20,75},{35,50},{50,20},{70,0}});
		Double pbScore = metric(pb, new double[][]{{.5,95},{1,85},{2,70},{4,45},{8,15},{12,0}});
		Double roeScore = metric(roe, new double[][]{{-10,0},{0,35},{5,50},{10,65},{15,80},{25,95},{35,100}});
		Double revGrowthScore = growth(revenueGrowth);
		Double epsGrowthScore = growth(epsGrowth);
		Double cashScore = metric(cashConversion, new double[][]{{0,0},{.3,30},{.7,65},{1,85},{1.3,100}});
		Double fcfScore = metric(fcfMargin, new double[][]{{-20,0},{-5,25},{0,50},{5,75},{15,100}});
		Double drawdownScore = metric(drawdown, new double[][]{{-70,100},{-50,85},{-30,65},{-15,40},{0,0}});
		Double debtScore = metric(debtEquity, new double[][]{{0,100},{.5,85},{1,65},{2,35},{3,15},{4,0}});
		Double payoutScore = metric(payout, new double[][]{{0,100},{30,95},{50,85},{75,65},{100,35},{150,0}});
		Double yieldScore = metric(dividendYield, new double[][]{{0,0},{1,45},{2,70},{4,90},{7,75},{12,30}});
		Double pegGrowth = epsGrowth;
		Double peg = pe != null && pegGrowth != null && pegGrowth > 0 ? pe / pegGrowth : null;
		Double pegScore = metric(peg, new double[][]{{0,100},{.75,95},{1,90},{1.5,75},{2.5,50},{4,20},{6,0}});
		Double consistency = epsConsistency(data.annual);
		boolean bank = sector.toLowerCase(Locale.ROOT).matches(".*(bank|nbfc|financial|finance).*?");
		Double leverage = bank ? null : debtScore;

		ArrayList<Principle> result = new ArrayList<>();
		result.add(score("Value", factor("P/E valuation",15,peScore), factor("P/B valuation",15,pbScore),
				factor("ROE / quality",20,roeScore), factor("Earnings and cash conversion",15,cashScore),
				factor("Governance disclosure",15,null), factor("Ownership evidence",5,null),
				factor("Price dislocation",5,drawdownScore), factor("Policy / macro evidence",10,null)));
		result.add(score("Growth", factor("Revenue CAGR (3y)",15,revGrowthScore), factor("EPS CAGR (3y)",15,epsGrowthScore),
				factor("Reinvestment proxy: ROE",10,roeScore), factor("Reinvestment proxy: FCF margin",10,fcfScore),
				factor("Earnings consistency",15,consistency), factor("Market share / TAM",15,null),
				factor("Valuation",10,peScore), factor("Governance",5,null), factor("Ownership",5,null)));
		result.add(score("Quality", factor("ROE proxy",25,roeScore), factor("Cash conversion",20,cashScore),
				factor("Moat evidence",20,null), factor("Governance / promoter pledge",20,null),
				factor("Valuation",5,pbScore), factor("Ownership",5,null), factor("News / policy",5,null)));
		result.add(score("GARP", factor("EPS growth",25,growth(epsGrowth)), factor("P/E",15,peScore),
				factor("PEG",10,pegScore), factor("ROE",15,roeScore), factor("Cash conversion",5,cashScore),
				factor("Guidance / earnings revisions",15,null), factor("Governance",5,null),
				factor("Ownership",5,null), factor("Technical drawdown",5,drawdownScore)));
		result.add(score("Dividend / Income", factor("Dividend payout",20,payoutScore), factor("Dividend yield",10,yieldScore),
				factor("Free cash flow margin",15,fcfScore), factor("Free cash flow / dividend coverage",10,null),
				factor("Debt / equity",20,leverage), factor("Dividend history / growth",15,null),
				factor("Governance",5,null), factor("Policy / macro",5,null)));
		result.add(score("Contrarian", factor("P/E dislocation",10,peScore), factor("P/B dislocation",10,pbScore),
				factor("Valuation history / peers",5,null), factor("Solvency",20,leverage),
				factor("Earnings recovery",20,epsGrowthScore), factor("Price drawdown",15,drawdownScore),
				factor("Governance",10,null), factor("Ownership",5,null), factor("News catalysts",5,null)));
		return result;
	}

	private static Principle score(String name, Factor... factors) {
		double availableWeight = 0;
		double total = 0;
		ArrayList<String> details = new ArrayList<>();
		ArrayList<String> missing = new ArrayList<>();
		for (Factor factor : factors) {
			if (factor.score == null) missing.add(factor.name);
			else {
				availableWeight += factor.weight;
				total += factor.score * factor.weight;
				details.add(String.format(Locale.US, "%s %.0f/100", factor.name, factor.score));
			}
		}
		Double value = availableWeight == 0 ? null : Math.round(total / availableWeight * 10) / 10.0;
		StringBuilder text = new StringBuilder(String.format(Locale.US, "Evidence coverage %.0f%%", availableWeight));
		if (!details.isEmpty()) text.append("\n\nAvailable evidence\n• ").append(String.join("\n• ", details));
		if (!missing.isEmpty()) text.append("\n\nNot available\n• ").append(String.join("\n• ", missing));
		text.append("\n\nEducational evidence score only; missing inputs are excluded, not treated as zero.");
		return new Principle(name, value, availableWeight, text.toString());
	}

	private static Factor factor(String name, double weight, Double score) { return new Factor(name, weight, score); }

	private static AnnualFinancials latest(FundamentalData data) {
		return data == null || data.annual.isEmpty() ? null : data.annual.get(data.annual.size() - 1);
	}

	private static Double cagr(List<AnnualFinancials> annual, boolean revenue) {
		if (annual.size() < 2) return null;
		AnnualFinancials lastRow = null;
		AnnualFinancials firstRow = null;
		for (int i = annual.size() - 1; i >= 0; i--) {
			AnnualFinancials row = annual.get(i);
			Double value = revenue ? row.revenue : row.eps;
			if (positive(value)) { lastRow = row; break; }
		}
		if (lastRow == null) return null;
		int lastYear = year(lastRow.periodEnd);
		for (int i = annual.size() - 1; i >= 0; i--) {
			AnnualFinancials row = annual.get(i);
			int difference = lastYear - year(row.periodEnd);
			Double value = revenue ? row.revenue : row.eps;
			if (difference >= 3 && difference <= 5 && positive(value)) { firstRow = row; break; }
		}
		if (firstRow == null) return null;
		Double from = revenue ? firstRow.revenue : firstRow.eps;
		Double to = revenue ? lastRow.revenue : lastRow.eps;
		int years = lastYear - year(firstRow.periodEnd);
		if (years <= 0 || !positive(from) || !positive(to)) return null;
		return (Math.pow(to / from, 1.0 / years) - 1) * 100;
	}

	private static int year(String date) {
		try { return Integer.parseInt(date.substring(0, 4)); }
		catch (RuntimeException ignored) { return -1; }
	}

	private static Double epsConsistency(List<AnnualFinancials> annual) {
		int count = 0;
		int positive = 0;
		for (int i = annual.size() - 1; i >= 0 && count < 8; i--) {
			Double eps = annual.get(i).eps;
			if (eps == null) continue;
			if (eps > 0) positive++;
			count++;
		}
		return count == 8 ? positive / 8.0 * 100 : null;
	}

	private static Double growth(Double value) {
		return metric(value, new double[][]{{-25,0},{-10,25},{0,50},{10,68},{20,82},{35,95},{50,100}});
	}

	private static Double metric(Double value, double[][] anchors) {
		if (value == null || !Double.isFinite(value)) return null;
		if (value <= anchors[0][0]) return anchors[0][1];
		for (int i = 1; i < anchors.length; i++) {
			if (value <= anchors[i][0]) {
				double fraction = (value - anchors[i-1][0]) / (anchors[i][0] - anchors[i-1][0]);
				return anchors[i-1][1] + fraction * (anchors[i][1] - anchors[i-1][1]);
			}
		}
		return anchors[anchors.length - 1][1];
	}

	private static Double ratio(Double numerator, Double denominator) {
		return numerator == null || denominator == null || !Double.isFinite(numerator)
				|| !Double.isFinite(denominator) || denominator == 0 ? null : finite(numerator / denominator);
	}

	private static Double percent(Double numerator, Double denominator) {
		return numerator == null || denominator == null || !Double.isFinite(numerator)
				|| !Double.isFinite(denominator) || denominator == 0 ? null : finite(numerator / denominator * 100);
	}

	private static Double finite(double value) { return Double.isFinite(value) ? value : null; }
	private static boolean positive(Double value) { return value != null && Double.isFinite(value) && value > 0; }

	private static String display(Double value, String unit) {
		return value == null ? "Unavailable" : String.format(Locale.US, "%.2f%s", value, unit);
	}

	private static String displayPercent(Double value) {
		return value == null ? "Unavailable" : String.format(Locale.US, "%.2f%%", value);
	}
}
