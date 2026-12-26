package com.aiva.mobile;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.util.AttributeSet;
import android.view.View;

import java.util.List;

final class PriceChartView extends View {
	private final Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
	private final Paint grid = new Paint(Paint.ANTI_ALIAS_FLAG);
	private final Paint text = new Paint(Paint.ANTI_ALIAS_FLAG);
	private List<PriceBar> bars;

	PriceChartView(Context context) {
		super(context);
		setup();
	}

	PriceChartView(Context context, AttributeSet attrs) {
		super(context, attrs);
		setup();
	}

	private void setup() {
		line.setColor(0xff56d5e8);
		line.setStyle(Paint.Style.STROKE);
		line.setStrokeWidth(dp(2));
		line.setStrokeJoin(Paint.Join.ROUND);
		line.setStrokeCap(Paint.Cap.ROUND);
		grid.setColor(0xff24344b);
		grid.setStrokeWidth(dp(1));
		text.setColor(0xff92a4bc);
		text.setTextSize(dp(11));
	}

	void setBars(List<PriceBar> values) {
		bars = values;
		invalidate();
	}

	@Override protected void onDraw(Canvas canvas) {
		super.onDraw(canvas);
		float left = dp(12), right = getWidth() - dp(12), top = dp(14), bottom = getHeight() - dp(12);
		for (int i = 0; i < 4; i++) {
			float y = top + (bottom - top) * i / 3f;
			canvas.drawLine(left, y, right, y, grid);
		}
		if (bars == null || bars.size() < 2) {
			text.setTextSize(dp(13));
			canvas.drawText("Import or fetch price history to view chart", left, getHeight() / 2f, text);
			return;
		}
		int start = Math.max(0, bars.size() - 180);
		double min = Double.POSITIVE_INFINITY, max = Double.NEGATIVE_INFINITY;
		for (int i = start; i < bars.size(); i++) {
			min = Math.min(min, bars.get(i).close);
			max = Math.max(max, bars.get(i).close);
		}
		if (max == min) { max += 1; min -= 1; }
		float width = right - left;
		float height = bottom - top;
		Path path = new Path();
		int count = bars.size() - start;
		for (int i = 0; i < count; i++) {
			float x = left + width * i / Math.max(1, count - 1);
			float y = bottom - (float) ((bars.get(start + i).close - min) / (max - min)) * height;
			if (i == 0) path.moveTo(x, y); else path.lineTo(x, y);
		}
		canvas.drawPath(path, line);
		text.setTextSize(dp(10));
		canvas.drawText(String.format(java.util.Locale.US, "₹%.2f", max), left, top - dp(2), text);
		String date = bars.get(bars.size() - 1).date;
		float dateWidth = text.measureText(date);
		canvas.drawText(date, right - dateWidth, getHeight() - dp(1), text);
	}

	private float dp(float value) {
		return value * getResources().getDisplayMetrics().density;
	}
}
