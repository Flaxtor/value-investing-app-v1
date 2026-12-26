package com.aiva.mobile;

final class Company {
	final String symbol;
	final String name;
	final String sector;

	Company(String symbol, String name, String sector) {
		this.symbol = symbol;
		this.name = name;
		this.sector = sector;
	}

	@Override public String toString() {
		return symbol + " · " + name;
	}

	static final Company[] UNIVERSE = {
		new Company("RELIANCE", "Reliance Industries", "Refineries"),
		new Company("TCS", "Tata Consultancy Services", "IT - Software"),
		new Company("HDFCBANK", "HDFC Bank", "Banking"),
		new Company("ICICIBANK", "ICICI Bank", "Banking"),
		new Company("INFY", "Infosys", "IT - Software"),
		new Company("LT", "Larsen & Toubro", "Infrastructure"),
		new Company("SUNPHARMA", "Sun Pharmaceutical Industries", "Pharmaceuticals"),
		new Company("ITC", "ITC", "FMCG"),
		new Company("MARUTI", "Maruti Suzuki India", "Automobiles"),
		new Company("TATAMOTORS", "Tata Motors", "Automobiles"),
		new Company("IOC", "Indian Oil Corporation", "Refineries"),
		new Company("BPCL", "Bharat Petroleum Corporation", "Refineries"),
		new Company("BHARTIARTL", "Bharti Airtel", "Telecommunications"),
		new Company("HCLTECH", "HCL Technologies", "IT - Software"),
		new Company("WIPRO", "Wipro", "IT - Software"),
		new Company("BAJAJFINSV", "Bajaj Finserv", "Finance - Investment"),
		new Company("ABCAPITAL", "Aditya Birla Capital", "Finance - Investment"),
		new Company("CHOLAHLDNG", "Cholamandalam Financial Holdings", "Finance - Investment"),
		new Company("JIOFIN", "Jio Financial Services", "Financial Services")
	};
}
