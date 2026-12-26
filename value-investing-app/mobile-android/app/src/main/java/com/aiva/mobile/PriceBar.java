package com.aiva.mobile;

final class PriceBar {
	final String date;
	final double open;
	final double high;
	final double low;
	final double close;
	final double volume;

	PriceBar(String date, double open, double high, double low, double close, double volume) {
		this.date = date;
		this.open = open;
		this.high = high;
		this.low = low;
		this.close = close;
		this.volume = volume;
	}
}
