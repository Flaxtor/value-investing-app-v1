package com.aiva.mobile;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

final class TechnicalAnalysis {
	final double close;
	final Double sma50;
	final Double sma200;
	final Double rsi14;
	final Double macd;
	final Double macdSignal;
	final Double atr14;
	final Double volatility20Pct;
	final Double volatility60Pct;
	final Double high52w;
	final Double low52w;
	final Double drawdownPct;
	final Double volumeRatio;
	final Double trendFactor;
	final Double volumeFactor;
	final Double riskFactor;
	final Double score;
	final double coverage;
	final String asOf;
	final List<String> flags;

	private TechnicalAnalysis(List<PriceBar> bars) {
		int n = bars.size();
		close = bars.get(n - 1).close;
		sma50 = averageClose(bars, 50);
		sma200 = averageClose(bars, 200);
		rsi14 = rsi(bars, 14);
		macd = ema(bars, 12) - ema(bars, 26);
		macdSignal = emaOfMacd(bars);
		atr14 = atr(bars, 14);
		volatility20Pct = volatility(bars, 20, 15);
		volatility60Pct = volatility(bars, 60, 40);
		int tailStart = Math.max(0, n - 252);
		double high = Double.NEGATIVE_INFINITY;
		double low = Double.POSITIVE_INFINITY;
		double peak = Double.NEGATIVE_INFINITY;
		for (int i = tailStart; i < n; i++) {
			PriceBar bar = bars.get(i);
			high = Math.max(high, bar.close);
			low = Math.min(low, bar.close);
			peak = Math.max(peak, bar.close);
		}
		high52w = high;
		low52w = low;
		drawdownPct = (close / peak - 1) * 100;
		asOf = bars.get(n - 1).date;

		List<String> warnings = new ArrayList<>();
		boolean recentDiscontinuity = false;
		for (int i = Math.max(1, n - 200); i < n; i++) {
			double change = bars.get(i).close / bars.get(i - 1).close - 1;
			if (Math.abs(change) > 0.20) {
				recentDiscontinuity = true;
				warnings.add(String.format(java.util.Locale.US,
						"Possible corporate-action discontinuity on %s: %.1f%% daily close change. Review adjusted-price data.",
						bars.get(i).date, change * 100));
			}
		}
		if (!recentDiscontinuity && sma50 != null && sma200 != null) {
			trendFactor = (close > sma50 ? 40.0 : 0.0) + (close > sma200 ? 40.0 : 0.0)
					+ (sma50 > sma200 ? 20.0 : 0.0);
		} else {
			trendFactor = null;
		}

		double recentVolume = averageVolume(bars, 20);
		double baseVolume = averageVolume(bars, 60);
		volumeRatio = recentVolume > 0 && baseVolume > 0 ? recentVolume / baseVolume : null;
		volumeFactor = volumeRatio == null ? null : Math.max(0, Math.min(100, volumeRatio / 1.5 * 100));

		if (volatility60Pct != null) {
			double annualizedVol = volatility60Pct / 100;
			double volComponent = Math.max(0, Math.min(1, 1 - annualizedVol));
			double drawdownComponent = Math.max(0, Math.min(1, 1 - Math.abs(drawdownPct) / 50));
			riskFactor = (volComponent * 0.6 + drawdownComponent * 0.4) * 100;
		} else {
			riskFactor = null;
		}

		double weightedScore = 0;
		double availableWeight = 0;
		if (trendFactor != null) { weightedScore += trendFactor * 35; availableWeight += 35; }
		if (volumeFactor != null) { weightedScore += volumeFactor * 15; availableWeight += 15; }
		if (riskFactor != null) { weightedScore += riskFactor * 15; availableWeight += 15; }
		score = availableWeight == 0 ? null : weightedScore / availableWeight;
		coverage = availableWeight / 65.0;
		flags = Collections.unmodifiableList(warnings);
	}

	static TechnicalAnalysis calculate(List<PriceBar> bars) {
		if (bars == null || bars.isEmpty()) return null;
		return new TechnicalAnalysis(bars);
	}

	private static Double averageClose(List<PriceBar> bars, int period) {
		if (bars.size() < period) return null;
		double sum = 0;
		for (int i = bars.size() - period; i < bars.size(); i++) sum += bars.get(i).close;
		return sum / period;
	}

	private static double averageVolume(List<PriceBar> bars, int period) {
		if (bars.size() < period) return 0;
		double sum = 0;
		for (int i = bars.size() - period; i < bars.size(); i++) sum += bars.get(i).volume;
		return sum / period;
	}

	private static double ema(List<PriceBar> bars, int period) {
		double alpha = 2.0 / (period + 1);
		double result = bars.get(0).close;
		for (int i = 1; i < bars.size(); i++) result = alpha * bars.get(i).close + (1 - alpha) * result;
		return result;
	}

	private static double emaOfMacd(List<PriceBar> bars) {
		double fast = bars.get(0).close;
		double slow = fast;
		double signal = 0;
		double fastAlpha = 2.0 / 13;
		double slowAlpha = 2.0 / 27;
		double signalAlpha = 2.0 / 10;
		for (int i = 1; i < bars.size(); i++) {
			double close = bars.get(i).close;
			fast = fastAlpha * close + (1 - fastAlpha) * fast;
			slow = slowAlpha * close + (1 - slowAlpha) * slow;
			double value = fast - slow;
			signal = signalAlpha * value + (1 - signalAlpha) * signal;
		}
		return signal;
	}

	private static Double rsi(List<PriceBar> bars, int period) {
		if (bars.size() <= period) return null;
		double firstChange = bars.get(1).close - bars.get(0).close;
		double averageGain = Math.max(firstChange, 0);
		double averageLoss = Math.max(-firstChange, 0);
		double alpha = 1.0 / period;
		for (int i = 2; i < bars.size(); i++) {
			double change = bars.get(i).close - bars.get(i - 1).close;
			averageGain = alpha * Math.max(change, 0) + (1 - alpha) * averageGain;
			averageLoss = alpha * Math.max(-change, 0) + (1 - alpha) * averageLoss;
		}
		if (averageLoss == 0) return averageGain == 0 ? null : 100.0;
		double relativeStrength = averageGain / averageLoss;
		return 100 - 100 / (1 + relativeStrength);
	}

	private static Double atr(List<PriceBar> bars, int period) {
		if (bars.size() < period + 1) return null;
		double sum = 0;
		for (int i = bars.size() - period; i < bars.size(); i++) {
			PriceBar current = bars.get(i);
			double previousClose = bars.get(i - 1).close;
			sum += Math.max(current.high - current.low,
					Math.max(Math.abs(current.high - previousClose), Math.abs(current.low - previousClose)));
		}
		return sum / period;
	}

	private static Double volatility(List<PriceBar> bars, int window, int minPeriods) {
		int count = Math.min(window, bars.size() - 1);
		if (count < minPeriods) return null;
		int start = bars.size() - count;
		double mean = 0;
		double[] returns = new double[count];
		for (int i = 0; i < count; i++) {
			returns[i] = Math.log(bars.get(start + i).close / bars.get(start + i - 1).close);
			mean += returns[i];
		}
		mean /= count;
		double squares = 0;
		for (double value : returns) squares += (value - mean) * (value - mean);
		return Math.sqrt(squares / (count - 1) * 252) * 100;
	}
}
