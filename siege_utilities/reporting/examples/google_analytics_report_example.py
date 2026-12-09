"""
Enhanced Google Analytics Report Example

This example demonstrates a comprehensive GA4 report with:
1. KPI Dashboard with metric cards
2. Period-over-period comparison
3. Traffic source analysis
4. Geographic visualization
5. Page performance tables
6. Funnel visualization
7. Insights and recommendations

Requirements:
- siege_utilities with reporting extras
- The main demo uses generated sample data and needs no credentials.
- Google Analytics credentials are needed only for fetch_real_ga4_data.
"""
from __future__ import annotations

import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime, timedelta
from typing import (
    Dict,
    List,
    Any,
    Optional,
    Sequence,
    SupportsFloat,
    TextIO,
)
import logging
import subprocess
import tempfile

from siege_utilities.reporting._markup import _escape_paragraph

# ReportLab imports
try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.lib.enums import (
        TA_CENTER,
        TA_LEFT,
    )
    from reportlab.platypus import (
        SimpleDocTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
        PageBreak,
        Image as RLImage,
        Flowable,
    )
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False

# Matplotlib for additional charts
try:
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False

# siege_utilities imports

__all__ = [
    'KPICard',
    'SparklineChart',
    'create_heatmapped_table_style',
    'generate_sample_ga_data',
    'fetch_real_ga4_data',
    'create_kpi_dashboard',
    'create_traffic_trend_chart',
    'create_traffic_sources_chart',
    'create_device_breakdown_chart',
    'create_top_pages_table',
    'create_traffic_sources_table',
    'create_geo_table',
    'create_geo_country_chart',
    'create_geo_region_chart',
    'create_geo_city_scatter',
    'create_continent_donut_chart',
    'create_geo_summary_table',
    'create_period_comparison_chart',
    'create_footnote_paragraph',
    'generate_insights',
    'generate_recommendations',
    'generate_ga_report_pdf',
    'export_design_kit',
    'main',
]

log = logging.getLogger(__name__)


def _safe_int(value, default: int = 0) -> int:
    """Coerce a value to int, returning *default* for None/NaN/non-numeric."""
    if value is None:
        return default
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def _ga4_percentage(value: SupportsFloat | str) -> float:
    """Convert an API ratio once; reject unexpected scales instead of guessing."""
    ratio = float(value)
    if not 0 <= ratio <= 1:
        raise ValueError(f"Expected GA4 rate in the 0–1 range, got {value!r}")
    return ratio * 100


def _session_weighted_rate(
    rates: Sequence[float], sessions: Sequence[float],
) -> float | None:
    """Aggregate daily percentages using their session counts.

    Returns ``None`` when the period has no sessions: a rate over zero
    sessions is 0/0, so it is unavailable rather than 0.0% (#1579).
    """
    total = sum(sessions)
    if not total:
        return None
    return sum(rate * count for rate, count in zip(rates, sessions)) / total


def _format_optional(value: float | None, spec: str, suffix: str = '') -> str:
    """Render unavailable metrics or comparisons without inventing a number."""
    return 'N/A' if value is None else f"{value:{spec}}{suffix}"


if not REPORTLAB_AVAILABLE:
    Flowable = object
    inch = 72.0


class KPICard(Flowable):
    """A custom flowable for displaying KPI metrics in a card format."""

    def __init__(self, title: str, value: str, change: float = None,
                 change_label: str = "vs prior period", width: float = 2*inch,
                 height: float = 1.2*inch, primary_color: tuple = (0.2, 0.4, 0.8)):
        Flowable.__init__(self)
        self.title = title
        self.value = value
        self.change = change
        self.change_label = change_label
        self.width = width
        self.height = height
        self.primary_color = primary_color

    def draw(self):
        """Draw the KPI card."""
        # Background
        self.canv.setFillColorRGB(0.97, 0.97, 0.97)
        self.canv.roundRect(0, 0, self.width, self.height, 5, fill=1, stroke=0)

        # Top accent bar
        self.canv.setFillColorRGB(*self.primary_color)
        self.canv.rect(0, self.height - 4, self.width, 4, fill=1, stroke=0)

        # Title
        self.canv.setFillColorRGB(0.4, 0.4, 0.4)
        self.canv.setFont("Helvetica", 9)
        self.canv.drawString(10, self.height - 20, self.title)

        # Value
        self.canv.setFillColorRGB(0.1, 0.1, 0.1)
        self.canv.setFont("Helvetica-Bold", 20)
        self.canv.drawString(10, self.height - 50, self.value)

        # Change indicator
        if self.change is not None:
            if self.change >= 0:
                self.canv.setFillColorRGB(0.2, 0.7, 0.3)
                arrow = "\u25B2"  # Up arrow
                change_text = f"{arrow} {self.change:+.1f}%"
            else:
                self.canv.setFillColorRGB(0.8, 0.2, 0.2)
                arrow = "\u25BC"  # Down arrow
                change_text = f"{arrow} {abs(self.change):.1f}%"

            self.canv.setFont("Helvetica", 10)
            self.canv.drawString(10, self.height - 70, change_text)

            self.canv.setFillColorRGB(0.5, 0.5, 0.5)
            self.canv.setFont("Helvetica", 8)
            self.canv.drawString(10, self.height - 85, self.change_label)


class SparklineChart(Flowable):
    """A compact sparkline chart for inline trends."""

    def __init__(self, data: List[float], width: float = 1.5*inch,
                 height: float = 0.4*inch, color: tuple = (0.2, 0.4, 0.8)):
        Flowable.__init__(self)
        self.data = data
        self.width = width
        self.height = height
        self.color = color

    def draw(self):
        """Draw the sparkline."""
        if not self.data or len(self.data) < 2:
            return

        # Normalize data to fit
        min_val = min(self.data)
        max_val = max(self.data)
        range_val = max_val - min_val if max_val != min_val else 1

        normalized = [(v - min_val) / range_val for v in self.data]

        # Calculate points
        x_step = self.width / (len(self.data) - 1)
        points = [(i * x_step, v * self.height * 0.8 + self.height * 0.1)
                  for i, v in enumerate(normalized)]

        # Draw line
        self.canv.setStrokeColorRGB(*self.color)
        self.canv.setLineWidth(1.5)

        path = self.canv.beginPath()
        path.moveTo(points[0][0], points[0][1])
        for x, y in points[1:]:
            path.lineTo(x, y)
        self.canv.drawPath(path, stroke=1, fill=0)

        # Draw end point
        self.canv.setFillColorRGB(*self.color)
        self.canv.circle(points[-1][0], points[-1][1], 2, fill=1)


def create_heatmapped_table_style(table_data: List[List], value_column_index: int,
                                   base_style: Optional[List] = None,
                                   color_scheme: str = 'blue') -> TableStyle:
    """
    Create a TableStyle with heatmap coloring based on scalar values in a column.

    Salvaged from Masai-Interactive/google_analytics_reports StructuredGAReportGenerator.

    Args:
        table_data: Table data including header row
        value_column_index: Index of column with numeric values for heatmapping
        base_style: Base style commands (list of tuples). If None, uses professional defaults.
        color_scheme: Color gradient scheme ('blue', 'green', 'red', 'purple')

    Returns:
        TableStyle with heatmap row coloring applied
    """
    if base_style is None:
        base_style = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2c3e50')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 9),
            ('FONTSIZE', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#bdc3c7')),
        ]

    # Extract numeric values from data rows (skip header)
    values = []
    for row in table_data[1:]:
        try:
            val_str = str(row[value_column_index]).replace(',', '').replace('%', '').replace('+', '')
            values.append(float(val_str))
        except (ValueError, IndexError):
            values.append(0)

    if not values:
        return TableStyle(base_style)

    min_val = min(values)
    max_val = max(values)
    val_range = max_val - min_val if max_val != min_val else 1

    style_commands = list(base_style)

    schemes = {
        'blue': lambda i: (235 - int(i * 80), 245 - int(i * 40), 255 - int(i * 30)),
        'green': lambda i: (235 - int(i * 80), 250 - int(i * 20), 235 - int(i * 80)),
        'red': lambda i: (255 - int(i * 30), 235 - int(i * 80), 235 - int(i * 80)),
        'purple': lambda i: (245 - int(i * 40), 235 - int(i * 80), 255 - int(i * 20)),
    }
    color_fn = schemes.get(color_scheme, schemes['blue'])

    for i, value in enumerate(values):
        intensity = (value - min_val) / val_range
        r, g, b = color_fn(intensity)
        r, g, b = max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))
        heat_color = colors.HexColor(f"#{r:02x}{g:02x}{b:02x}")
        style_commands.append(('BACKGROUND', (0, i + 1), (-1, i + 1), heat_color))

    return TableStyle(style_commands)


def generate_sample_ga_data(start_date: datetime, end_date: datetime) -> Dict[str, Any]:
    """
    Generate sample Google Analytics data for demonstration.
    In production, this would fetch from the GA4 API.
    """
    days = (end_date - start_date).days + 1
    dates = [start_date + timedelta(days=i) for i in range(days)]

    # Generate realistic daily traffic patterns
    np.random.seed(42)
    base_users = 1500
    weekly_pattern = [1.0, 0.95, 0.9, 0.85, 1.1, 0.7, 0.6]  # Mon-Sun

    daily_users = []
    daily_sessions = []
    daily_pageviews = []
    daily_bounce_rate = []
    daily_avg_duration = []

    for i, date in enumerate(dates):
        weekday = date.weekday()
        trend = 1 + 0.001 * i  # Slight upward trend
        seasonal = weekly_pattern[weekday]
        noise = np.random.normal(1, 0.1)

        users = int(base_users * trend * seasonal * noise)
        sessions = int(users * np.random.uniform(1.1, 1.4))
        pageviews = int(sessions * np.random.uniform(2.5, 4.0))
        bounce = np.random.uniform(35, 55)
        duration = np.random.uniform(90, 180)

        daily_users.append(users)
        daily_sessions.append(sessions)
        daily_pageviews.append(pageviews)
        daily_bounce_rate.append(bounce)
        daily_avg_duration.append(duration)

    # Calculate totals and changes
    total_users = sum(daily_users)
    total_sessions = sum(daily_sessions)
    total_pageviews = sum(daily_pageviews)
    avg_bounce_rate = np.mean(daily_bounce_rate)
    avg_session_duration = np.mean(daily_avg_duration)

    # Traffic sources
    traffic_sources = [
        {'source': 'organic', 'medium': 'search', 'sessions': int(total_sessions * 0.45),
         'users': int(total_users * 0.42), 'bounce_rate': 42.3, 'avg_duration': 145.2},
        {'source': 'direct', 'medium': '(none)', 'sessions': int(total_sessions * 0.25),
         'users': int(total_users * 0.28), 'bounce_rate': 38.7, 'avg_duration': 168.5},
        {'source': 'google', 'medium': 'cpc', 'sessions': int(total_sessions * 0.15),
         'users': int(total_users * 0.14), 'bounce_rate': 52.1, 'avg_duration': 98.3},
        {'source': 'social', 'medium': 'referral', 'sessions': int(total_sessions * 0.10),
         'users': int(total_users * 0.11), 'bounce_rate': 58.4, 'avg_duration': 72.1},
        {'source': 'email', 'medium': 'newsletter', 'sessions': int(total_sessions * 0.05),
         'users': int(total_users * 0.05), 'bounce_rate': 35.2, 'avg_duration': 192.7},
    ]

    # Top pages
    top_pages = [
        {'page': '/', 'pageviews': int(total_pageviews * 0.25), 'unique_views': int(total_pageviews * 0.22),
         'avg_time': 45.3, 'bounce_rate': 35.2, 'exit_rate': 28.4},
        {'page': '/products', 'pageviews': int(total_pageviews * 0.18), 'unique_views': int(total_pageviews * 0.15),
         'avg_time': 92.1, 'bounce_rate': 42.1, 'exit_rate': 35.7},
        {'page': '/about', 'pageviews': int(total_pageviews * 0.12), 'unique_views': int(total_pageviews * 0.10),
         'avg_time': 68.4, 'bounce_rate': 48.3, 'exit_rate': 42.1},
        {'page': '/contact', 'pageviews': int(total_pageviews * 0.08), 'unique_views': int(total_pageviews * 0.07),
         'avg_time': 120.5, 'bounce_rate': 25.1, 'exit_rate': 55.2},
        {'page': '/blog/post-1', 'pageviews': int(total_pageviews * 0.06), 'unique_views': int(total_pageviews * 0.05),
         'avg_time': 185.2, 'bounce_rate': 62.3, 'exit_rate': 58.4},
    ]

    # Geographic data (top regions) — enriched with lat/lon and continent
    geo_data = [
        {'country': 'United States', 'region': 'California', 'city': 'Los Angeles',
         'lat': 34.0522, 'lon': -118.2437, 'continent': 'North America',
         'sessions': int(total_sessions * 0.15), 'users': int(total_users * 0.14)},
        {'country': 'United States', 'region': 'New York', 'city': 'New York',
         'lat': 40.7128, 'lon': -74.0060, 'continent': 'North America',
         'sessions': int(total_sessions * 0.12), 'users': int(total_users * 0.11)},
        {'country': 'United States', 'region': 'Texas', 'city': 'Houston',
         'lat': 29.7604, 'lon': -95.3698, 'continent': 'North America',
         'sessions': int(total_sessions * 0.08), 'users': int(total_users * 0.08)},
        {'country': 'United States', 'region': 'Illinois', 'city': 'Chicago',
         'lat': 41.8781, 'lon': -87.6298, 'continent': 'North America',
         'sessions': int(total_sessions * 0.06), 'users': int(total_users * 0.06)},
        {'country': 'United States', 'region': 'Florida', 'city': 'Miami',
         'lat': 25.7617, 'lon': -80.1918, 'continent': 'North America',
         'sessions': int(total_sessions * 0.05), 'users': int(total_users * 0.05)},
        {'country': 'United Kingdom', 'region': 'England', 'city': 'London',
         'lat': 51.5074, 'lon': -0.1278, 'continent': 'Europe',
         'sessions': int(total_sessions * 0.04), 'users': int(total_users * 0.04)},
        {'country': 'Canada', 'region': 'Ontario', 'city': 'Toronto',
         'lat': 43.6532, 'lon': -79.3832, 'continent': 'North America',
         'sessions': int(total_sessions * 0.03), 'users': int(total_users * 0.03)},
        {'country': 'Germany', 'region': 'Berlin', 'city': 'Berlin',
         'lat': 52.5200, 'lon': 13.4050, 'continent': 'Europe',
         'sessions': int(total_sessions * 0.025), 'users': int(total_users * 0.025)},
        {'country': 'Australia', 'region': 'New South Wales', 'city': 'Sydney',
         'lat': -33.8688, 'lon': 151.2093, 'continent': 'Oceania',
         'sessions': int(total_sessions * 0.02), 'users': int(total_users * 0.02)},
        {'country': 'India', 'region': 'Maharashtra', 'city': 'Mumbai',
         'lat': 19.0760, 'lon': 72.8777, 'continent': 'Asia',
         'sessions': int(total_sessions * 0.015), 'users': int(total_users * 0.015)},
    ]

    # Device categories
    devices = [
        {'device': 'desktop', 'sessions': int(total_sessions * 0.52), 'bounce_rate': 38.2},
        {'device': 'mobile', 'sessions': int(total_sessions * 0.42), 'bounce_rate': 52.4},
        {'device': 'tablet', 'sessions': int(total_sessions * 0.06), 'bounce_rate': 44.1},
    ]

    # Prior period comparison (assume 10% growth)
    prior_users = int(total_users / 1.10)
    prior_sessions = int(total_sessions / 1.08)
    prior_bounce = avg_bounce_rate + 3.2
    prior_duration = avg_session_duration * 0.92

    # Generate prior period daily data for comparison charts
    prior_dates = [start_date - timedelta(days=days) + timedelta(days=i) for i in range(days)]
    prior_daily_sessions = [max(10, int(s * 0.9 + np.random.randint(-20, 20))) for s in daily_sessions]
    prior_daily_users = [max(5, int(u * 0.88 + np.random.randint(-15, 15))) for u in daily_users]

    # Best/worst day analysis
    best_day_idx = daily_sessions.index(max(daily_sessions))
    worst_day_idx = daily_sessions.index(min(daily_sessions))

    # Weekly aggregation
    daily_df = pd.DataFrame({
        'date': dates,
        'sessions': daily_sessions,
        'users': daily_users,
    })
    daily_df['week'] = daily_df['date'].apply(lambda d: d.isocalendar()[1])
    weekly_agg = daily_df.groupby('week').agg({'sessions': 'sum', 'users': 'sum'}).reset_index()
    best_week_idx = weekly_agg['sessions'].idxmax()
    worst_week_idx = weekly_agg['sessions'].idxmin()

    # Longitudinal sample data (simulated multi-year)
    current_year = end_date.year
    longitudinal_data = {}
    for offset in [2, 1, 0]:
        year = current_year - offset
        # Simulate growth: ~15% annually
        year_factor = (1.0 + 0.15) ** (2 - offset)
        year_sessions = int(total_sessions * 12 * year_factor)  # Annualize
        year_users = int(total_users * 12 * year_factor)
        longitudinal_data[str(year)] = {
            'sessions': year_sessions,
            'users': year_users,
            'pageviews': int(year_sessions * 3.2),
        }

    return {
        'date_range': {
            'start': start_date.strftime('%Y-%m-%d'),
            'end': end_date.strftime('%Y-%m-%d'),
        },
        'daily_data': {
            'dates': [d.strftime('%Y-%m-%d') for d in dates],
            'users': daily_users,
            'sessions': daily_sessions,
            'pageviews': daily_pageviews,
            'bounce_rate': daily_bounce_rate,
            'avg_duration': daily_avg_duration,
        },
        'totals': {
            'users': total_users,
            'sessions': total_sessions,
            'pageviews': total_pageviews,
            'avg_bounce_rate': avg_bounce_rate,
            'avg_session_duration': avg_session_duration,
            'pages_per_session': (total_pageviews / total_sessions) if total_sessions else 0,
        },
        'prior_period': {
            'users': prior_users,
            'sessions': prior_sessions,
            'avg_bounce_rate': prior_bounce,
            'avg_session_duration': prior_duration,
        },
        'prior_daily_data': {
            'dates': [d.strftime('%Y-%m-%d') for d in prior_dates],
            'sessions': prior_daily_sessions,
            'users': prior_daily_users,
        },
        'changes': {
            'users': (((total_users - prior_users) / prior_users) * 100) if prior_users else 0,
            'sessions': (((total_sessions - prior_sessions) / prior_sessions) * 100) if prior_sessions else 0,
            'bounce_rate': avg_bounce_rate - prior_bounce,
            'duration': (((avg_session_duration - prior_duration) / prior_duration) * 100) if prior_duration else 0,
        },
        'traffic_sources': traffic_sources,
        'top_pages': top_pages,
        'geo_data': geo_data,
        'devices': devices,
        'best_day': {
            'date': dates[best_day_idx].strftime('%Y-%m-%d'),
            'sessions': daily_sessions[best_day_idx],
            'users': daily_users[best_day_idx],
        },
        'worst_day': {
            'date': dates[worst_day_idx].strftime('%Y-%m-%d'),
            'sessions': daily_sessions[worst_day_idx],
            'users': daily_users[worst_day_idx],
        },
        'best_week': {
            'week': _safe_int(weekly_agg.loc[best_week_idx, 'week']),
            'sessions': _safe_int(weekly_agg.loc[best_week_idx, 'sessions']),
        },
        'worst_week': {
            'week': _safe_int(weekly_agg.loc[worst_week_idx, 'week']),
            'sessions': _safe_int(weekly_agg.loc[worst_week_idx, 'sessions']),
        },
        'weekly_data': weekly_agg.to_dict('records'),
        'longitudinal': longitudinal_data,
    }


def fetch_real_ga4_data(property_id: str, start_date: str, end_date: str,
                        credential_item_name: str = "Google Analytics Service Account - Multi-Client Reporter",
                        vault: Optional[str] = None,
                        account: Optional[str] = None,
                        service_account_data: Optional[Dict[str, Any]] = None,
                        ) -> Dict[str, Any]:
    """
    Fetch real GA4 data using GoogleAnalyticsConnector.

    If service_account_data is provided, uses it directly. Otherwise tries
    1Password (service account first, then OAuth2 fallback).
    Returns the same dict structure as generate_sample_ga_data() so notebook code
    works with either data source. Bounce rates are percentages (0–100); API
    ratios outside 0–1 are rejected. Missing prior data yields an empty
    prior_period and None changes. Unavailable page metrics are omitted.

    Salvaged from Masai-Interactive/google_analytics_reports.

    Args:
        property_id: GA4 property ID (e.g., '366963525')
        start_date: Start date string 'YYYY-MM-DD'
        end_date: End date string 'YYYY-MM-DD'
        credential_item_name: 1Password item name for service account
        vault: 1Password vault name (e.g., 'Private')
        account: 1Password account shorthand or UUID

    Returns:
        GA data dict matching generate_sample_ga_data() structure.

    Raises:
        ImportError: If required analytics dependencies are not installed.
        RuntimeError: If credential retrieval or GA4 API calls fail.
        ValueError: If the GA4 API returns no data.
    """
    try:
        from siege_utilities.analytics import GoogleAnalyticsConnector
        from siege_utilities.config import get_google_service_account_from_1password
    except ImportError as exc:
        raise ImportError(
            "GoogleAnalyticsConnector is required for fetching real GA4 data. "
            "Install with: pip install 'siege-utilities[analytics]'"
        ) from exc

    try:
        connector = None

        # Strategy 0: Use provided service account data directly
        if service_account_data:
            connector = GoogleAnalyticsConnector(
                auth_method="service_account",
                service_account_data=service_account_data,
            )

        # Strategy 1: Try service account credentials from 1Password
        if connector is None:
            try:
                sa_data = get_google_service_account_from_1password(
                    item_title=credential_item_name, vault=vault, account=account,
                )
                connector = GoogleAnalyticsConnector(
                    auth_method="service_account",
                    service_account_data=sa_data,
                )
            except (subprocess.CalledProcessError, OSError):
                log.info("Service account not found in 1Password — trying OAuth2")

        # Strategy 2: Try OAuth2 credentials from 1Password
        if connector is None:
            try:
                from siege_utilities.config import get_google_oauth_from_1password
            except ImportError as exc:
                raise ImportError(
                    "get_google_oauth_from_1password is required for OAuth2 fallback. "
                    "Install with: pip install 'siege-utilities[config]'"
                ) from exc

            try:
                oauth_creds = get_google_oauth_from_1password(vault=vault, account=account)
            except (subprocess.CalledProcessError, ValueError, OSError) as exc:
                raise RuntimeError(
                    "No GA credentials found in 1Password (service account or OAuth2). "
                    "Ensure 1Password CLI is configured and credentials are available."
                ) from exc

            connector = GoogleAnalyticsConnector(
                client_id=oauth_creds['client_id'],
                client_secret=oauth_creds['client_secret'],
                redirect_uri=oauth_creds.get('redirect_uri', 'http://localhost'),
            )
            token_path = Path.home() / '.siege_utilities' / 'ga_token.json'
            token_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                connector.authenticate(token_file=str(token_path))
            except (OSError, ValueError, RuntimeError) as exc:
                raise RuntimeError(
                    f"OAuth2 authentication failed: {exc}. "
                    "Check token file and credential configuration."
                ) from exc

        # Fetch daily metrics
        daily_df = connector.get_ga4_data(
            property_id=property_id,
            start_date=start_date,
            end_date=end_date,
            metrics=["sessions", "totalUsers", "screenPageViews", "bounceRate", "averageSessionDuration"],
            dimensions=["date"]
        )

        if daily_df is None or daily_df.empty:
            raise ValueError(
                f"No daily data returned from GA4 for property {property_id} "
                f"({start_date} to {end_date}). Verify the property ID and date range."
            )

        # Fetch traffic sources
        sources_df = connector.get_ga4_data(
            property_id=property_id,
            start_date=start_date,
            end_date=end_date,
            metrics=["sessions", "totalUsers", "bounceRate", "averageSessionDuration"],
            dimensions=["sessionDefaultChannelGrouping"]
        )

        # Fetch device categories
        device_df = connector.get_ga4_data(
            property_id=property_id,
            start_date=start_date,
            end_date=end_date,
            metrics=["sessions", "bounceRate"],
            dimensions=["deviceCategory"]
        )

        # Fetch geographic data
        geo_df = connector.get_ga4_data(
            property_id=property_id,
            start_date=start_date,
            end_date=end_date,
            metrics=["sessions", "totalUsers"],
            dimensions=["city", "region", "country"]
        )

        # Fetch top pages
        pages_df = connector.get_ga4_data(
            property_id=property_id,
            start_date=start_date,
            end_date=end_date,
            metrics=["screenPageViews", "bounceRate", "averageSessionDuration"],
            dimensions=["pagePath"]
        )

        # Convert daily data
        daily_df['date'] = pd.to_datetime(daily_df['date'])
        daily_df = daily_df.sort_values('date')
        dates = daily_df['date'].tolist()
        daily_sessions = daily_df['sessions'].astype(int).tolist()
        daily_users = daily_df['totalUsers'].astype(int).tolist()
        daily_pageviews = daily_df['screenPageViews'].astype(int).tolist()
        daily_bounce = [_ga4_percentage(value) for value in daily_df['bounceRate']]
        daily_duration = daily_df['averageSessionDuration'].astype(float).tolist()

        total_sessions = sum(daily_sessions)
        total_users = sum(daily_users)
        total_pageviews = sum(daily_pageviews)
        avg_bounce = _session_weighted_rate(daily_bounce, daily_sessions)
        avg_duration = float(np.mean(daily_duration)) if daily_duration else 0.0

        # Traffic sources
        traffic_sources = []
        if sources_df is not None and not sources_df.empty:
            for _, row in sources_df.nlargest(5, 'sessions').iterrows():
                traffic_sources.append({
                    'source': row.get('sessionDefaultChannelGrouping', 'unknown'),
                    'medium': 'channel',
                    'sessions': _safe_int(row.get('sessions', 0)),
                    'users': _safe_int(row.get('totalUsers', 0)),
                    'bounce_rate': _ga4_percentage(row.get('bounceRate', 0)),
                    'avg_duration': float(row.get('averageSessionDuration', 0) or 0),
                })

        # Devices
        devices = []
        if device_df is not None and not device_df.empty:
            for _, row in device_df.iterrows():
                devices.append({
                    'device': row.get('deviceCategory', 'unknown'),
                    'sessions': _safe_int(row.get('sessions', 0)),
                    'bounce_rate': _ga4_percentage(row.get('bounceRate', 0)),
                })

        # Geographic data (top 5 cities)
        geo_data = []
        if geo_df is not None and not geo_df.empty:
            for _, row in geo_df.nlargest(5, 'sessions').iterrows():
                geo_data.append({
                    'country': row.get('country', 'Unknown'),
                    'region': row.get('region', 'Unknown'),
                    'city': row.get('city', 'Unknown'),
                    'sessions': _safe_int(row.get('sessions', 0)),
                    'users': _safe_int(row.get('totalUsers', 0)),
                })

        # Top pages
        top_pages = []
        if pages_df is not None and not pages_df.empty:
            for _, row in pages_df.nlargest(5, 'screenPageViews').iterrows():
                pv = _safe_int(row.get('screenPageViews', 0))
                page = {
                    'page': row.get('pagePath', '/'),
                    'pageviews': pv,
                    'avg_time': float(row.get('averageSessionDuration', 0) or 0),
                    'bounce_rate': _ga4_percentage(row.get('bounceRate', 0)),
                }
                # Neither unique views nor exits can be inferred from pageviews
                # or bounces. Preserve an exit ratio only if the API supplies it.
                if pd.notna(row.get('exitRate')):
                    page['exit_rate'] = _ga4_percentage(row['exitRate'])
                top_pages.append(page)

        # Best/worst day
        best_day_idx = daily_sessions.index(max(daily_sessions))
        worst_day_idx = daily_sessions.index(min(daily_sessions))

        # Weekly aggregation
        daily_df_agg = pd.DataFrame({'date': dates, 'sessions': daily_sessions, 'users': daily_users})
        daily_df_agg['week'] = daily_df_agg['date'].apply(lambda d: d.isocalendar()[1])
        weekly_agg = daily_df_agg.groupby('week').agg({'sessions': 'sum', 'users': 'sum'}).reset_index()
        best_week_idx = weekly_agg['sessions'].idxmax()
        worst_week_idx = weekly_agg['sessions'].idxmin()

        # Prior period comparison (fetch prior period data)
        start_dt = datetime.strptime(start_date, '%Y-%m-%d')
        end_dt = datetime.strptime(end_date, '%Y-%m-%d')
        period_days = (end_dt - start_dt).days + 1
        prior_start = (start_dt - timedelta(days=period_days)).strftime('%Y-%m-%d')
        prior_end = (start_dt - timedelta(days=1)).strftime('%Y-%m-%d')

        prior_df = connector.get_ga4_data(
            property_id=property_id,
            start_date=prior_start,
            end_date=prior_end,
            metrics=["sessions", "totalUsers", "bounceRate", "averageSessionDuration"],
            dimensions=["date"]
        )

        prior_has_data = prior_df is not None and not prior_df.empty
        prior_period = {}
        changes = dict.fromkeys(('users', 'sessions', 'bounce_rate', 'duration'))
        if prior_has_data:
            prior_session_counts = prior_df['sessions'].astype(int).tolist()
            prior_sessions = sum(prior_session_counts)
            prior_users = int(prior_df['totalUsers'].astype(int).sum())
            prior_bounce = _session_weighted_rate(
                [_ga4_percentage(value) for value in prior_df['bounceRate']], prior_session_counts,
            )
            prior_duration = float(prior_df['averageSessionDuration'].astype(float).mean())
            prior_period = {
                'users': prior_users,
                'sessions': prior_sessions,
                'avg_bounce_rate': prior_bounce,
                'avg_session_duration': prior_duration,
            }
            changes = {
                'users': ((total_users - prior_users) / prior_users * 100) if prior_users else None,
                'sessions': ((total_sessions - prior_sessions) / prior_sessions * 100) if prior_sessions else None,
                'bounce_rate': avg_bounce - prior_bounce if prior_sessions and total_sessions else None,
                'duration': ((avg_duration - prior_duration) / prior_duration * 100) if prior_duration else None,
            }

        # Extract prior daily data for comparison charts
        prior_daily_dates = []
        prior_daily_sessions_list = []
        prior_daily_users_list = []
        if prior_has_data and 'date' in prior_df.columns:
            prior_sorted = prior_df.sort_values('date')
            prior_daily_dates = prior_sorted['date'].tolist()
            prior_daily_sessions_list = prior_sorted['sessions'].astype(int).tolist()
            prior_daily_users_list = prior_sorted['totalUsers'].astype(int).tolist()

        # Longitudinal data (fetch yearly totals)
        current_year = end_dt.year
        longitudinal_data = {}
        for offset in [2, 1, 0]:
            year = current_year - offset
            year_start = f"{year}-01-01"
            year_end = end_date if offset == 0 else f"{year}-12-31"
            try:
                year_df = connector.get_ga4_data(
                    property_id=property_id,
                    start_date=year_start,
                    end_date=year_end,
                    metrics=["sessions", "totalUsers", "screenPageViews"],
                    dimensions=["year"]
                )
                if year_df is not None and not year_df.empty:
                    longitudinal_data[str(year)] = {
                        'sessions': int(year_df['sessions'].sum()),
                        'users': int(year_df['totalUsers'].sum()),
                        'pageviews': int(year_df['screenPageViews'].sum()),
                    }
            except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
                log.debug(f"Could not fetch longitudinal data for {year}: {exc}")

        result = {
            'date_range': {'start': start_date, 'end': end_date},
            'daily_data': {
                'dates': [d.strftime('%Y-%m-%d') for d in dates],
                'users': daily_users,
                'sessions': daily_sessions,
                'pageviews': daily_pageviews,
                'bounce_rate': daily_bounce,
                'avg_duration': daily_duration,
            },
            'totals': {
                'users': total_users,
                'sessions': total_sessions,
                'pageviews': total_pageviews,
                'avg_bounce_rate': avg_bounce,
                'avg_session_duration': avg_duration,
                'pages_per_session': total_pageviews / total_sessions if total_sessions else 0,
            },
            'prior_period': prior_period,
            'prior_daily_data': {
                'dates': prior_daily_dates,
                'sessions': prior_daily_sessions_list,
                'users': prior_daily_users_list,
            },
            'changes': changes,
            'traffic_sources': traffic_sources,
            'top_pages': top_pages,
            'geo_data': geo_data,
            'devices': devices,
            'best_day': {
                'date': dates[best_day_idx].strftime('%Y-%m-%d'),
                'sessions': daily_sessions[best_day_idx],
                'users': daily_users[best_day_idx],
            },
            'worst_day': {
                'date': dates[worst_day_idx].strftime('%Y-%m-%d'),
                'sessions': daily_sessions[worst_day_idx],
                'users': daily_users[worst_day_idx],
            },
            'best_week': {
                'week': int(weekly_agg.loc[best_week_idx, 'week']),
                'sessions': int(weekly_agg.loc[best_week_idx, 'sessions']),
            },
            'worst_week': {
                'week': int(weekly_agg.loc[worst_week_idx, 'week']),
                'sessions': int(weekly_agg.loc[worst_week_idx, 'sessions']),
            },
            'weekly_data': weekly_agg.to_dict('records'),
            'longitudinal': longitudinal_data,
            'data_source': 'ga4_api',
        }

        log.info(f"Fetched real GA4 data: {total_sessions:,} sessions, {total_users:,} users")
        return result

    except (ValueError, TypeError, KeyError, AttributeError, OSError) as e:
        raise RuntimeError(f"Could not fetch real GA4 data: {e}") from e


def create_kpi_dashboard(ga_data: Dict[str, Any]) -> List[Flowable]:
    """Create a row of KPI cards for the dashboard section."""
    if not REPORTLAB_AVAILABLE:
        raise ImportError(
            "reportlab is required for KPI dashboard generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    totals = ga_data['totals']
    changes = ga_data['changes']

    kpis = [
        KPICard(
            title="Total Users",
            value=f"{totals['users']:,}",
            change=changes['users'],
            primary_color=(0.2, 0.5, 0.8)
        ),
        KPICard(
            title="Sessions",
            value=f"{totals['sessions']:,}",
            change=changes['sessions'],
            primary_color=(0.3, 0.6, 0.4)
        ),
        KPICard(
            title="Bounce Rate",
            value=_format_optional(totals['avg_bounce_rate'], '.1f', '%'),
            # Negative is good for bounce rate; absent comparisons stay absent.
            change=-changes['bounce_rate'] if changes['bounce_rate'] is not None else None,
            primary_color=(0.8, 0.4, 0.2)
        ),
        KPICard(
            title="Avg. Session Duration",
            value=f"{totals['avg_session_duration']:.0f}s",
            change=changes['duration'],
            primary_color=(0.6, 0.3, 0.7)
        ),
    ]

    # Create a table to hold KPI cards side by side
    kpi_table = Table([[kpi for kpi in kpis]], colWidths=[2.2*inch]*4)
    kpi_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))

    return [kpi_table, Spacer(1, 24)]


def create_traffic_trend_chart(ga_data: Dict[str, Any], width: float = 5.5*inch,
                                height: float = 3.5*inch,
                                vector_export_path: Optional[str] = None) -> str:
    """Create a line chart showing traffic trends over time.

    Args:
        ga_data: Google Analytics data dictionary.
        width: Chart width in points.
        height: Chart height in points.
        vector_export_path: If provided, save an SVG copy to this path.

    Returns:
        Path to the temporary PNG file.

    Raises:
        ImportError: If matplotlib is not installed.
    """
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    daily = ga_data['daily_data']
    dates = [datetime.strptime(d, '%Y-%m-%d') for d in daily['dates']]

    fig, ax = plt.subplots(figsize=(width/72, height/72), dpi=100)

    # Plot users and sessions
    ax.plot(dates, daily['users'], color='#3366cc', linewidth=2, label='Users')
    ax.plot(dates, daily['sessions'], color='#dc3912', linewidth=2, label='Sessions', alpha=0.7)

    # Formatting
    ax.set_xlabel('Date', fontsize=10)
    ax.set_ylabel('Count', fontsize=10)
    ax.set_title('Daily Users & Sessions', fontsize=12, fontweight='bold')
    ax.legend(loc='upper left', fontsize=9)
    ax.grid(True, alpha=0.3)

    # Format x-axis dates
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %d'))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(interval=1))
    plt.xticks(rotation=45, ha='right')

    plt.tight_layout()

    # Save vector copy before closing
    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')

    # Save to temporary file
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


def create_traffic_sources_chart(ga_data: Dict[str, Any], width: float = 5.5*inch,
                                  height: float = 3.5*inch,
                                  vector_export_path: Optional[str] = None) -> str:
    """Create a pie chart of traffic sources.

    Args:
        ga_data: Google Analytics data dictionary.
        width: Chart width in points.
        height: Chart height in points.
        vector_export_path: If provided, save an SVG copy to this path.

    Returns:
        Path to the temporary PNG file.

    Raises:
        ImportError: If matplotlib is not installed.
    """
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    sources = ga_data['traffic_sources']
    labels = [s['source'] for s in sources]
    values = [s['sessions'] for s in sources]
    colors = ['#3366cc', '#dc3912', '#ff9900', '#109618', '#990099']

    fig, ax = plt.subplots(figsize=(width/72, height/72), dpi=100)

    wedges, texts, autotexts = ax.pie(
        values, labels=labels, autopct='%1.1f%%',
        colors=colors, startangle=90,
        textprops={'fontsize': 9}
    )

    ax.set_title('Traffic Sources', fontsize=12, fontweight='bold')

    plt.tight_layout()

    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')

    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


def create_device_breakdown_chart(ga_data: Dict[str, Any], width: float = 5.5*inch,
                                   height: float = 3.5*inch,
                                   vector_export_path: Optional[str] = None) -> str:
    """Create a horizontal bar chart for device breakdown.

    Args:
        ga_data: Google Analytics data dictionary.
        width: Chart width in points.
        height: Chart height in points.
        vector_export_path: If provided, save an SVG copy to this path.

    Returns:
        Path to the temporary PNG file.

    Raises:
        ImportError: If matplotlib is not installed.
    """
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    devices = ga_data['devices']
    labels = [d['device'].title() for d in devices]
    values = [d['sessions'] for d in devices]

    fig, ax = plt.subplots(figsize=(width/72, height/72), dpi=100)

    bars = ax.barh(labels, values, color=['#3366cc', '#dc3912', '#ff9900'])
    ax.set_xlabel('Sessions', fontsize=9)
    ax.set_title('Sessions by Device', fontsize=11, fontweight='bold')

    # Add value labels
    for bar, val in zip(bars, values):
        ax.text(val + max(values)*0.02, bar.get_y() + bar.get_height()/2,
                f'{val:,}', va='center', fontsize=8)

    plt.tight_layout()

    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')

    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


def create_top_pages_table(ga_data: Dict[str, Any]) -> List[List[str]]:
    """Create table data for top pages."""
    pages = ga_data['top_pages']

    headers = ['Page', 'Pageviews', 'Unique Views', 'Avg. Time', 'Bounce Rate', 'Exit Rate']
    rows = []

    for page in pages:
        rows.append([
            page['page'][:40],  # Truncate long paths
            f"{page['pageviews']:,}",
            _format_optional(page.get('unique_views'), ','),
            f"{page['avg_time']:.1f}s",
            f"{page['bounce_rate']:.1f}%",
            _format_optional(page.get('exit_rate'), '.1f', '%'),
        ])

    return [headers] + rows


def create_traffic_sources_table(ga_data: Dict[str, Any]) -> List[List[str]]:
    """Create table data for traffic sources."""
    sources = ga_data['traffic_sources']

    headers = ['Source', 'Medium', 'Sessions', 'Users', 'Bounce Rate', 'Avg. Duration']
    rows = []

    for src in sources:
        rows.append([
            src['source'],
            src['medium'],
            f"{src['sessions']:,}",
            f"{src['users']:,}",
            f"{src['bounce_rate']:.1f}%",
            f"{src['avg_duration']:.1f}s",
        ])

    return [headers] + rows


def create_geo_table(ga_data: Dict[str, Any]) -> List[List[str]]:
    """Create table data for geographic breakdown."""
    geo = ga_data['geo_data']

    headers = ['City', 'Region', 'Sessions', 'Users']
    rows = []

    for loc in geo:
        rows.append([
            loc['city'],
            loc['region'],
            f"{loc['sessions']:,}",
            f"{loc['users']:,}",
        ])

    return [headers] + rows


def create_geo_country_chart(ga_data: Dict[str, Any], width: float = 5.5*inch,
                              height: float = 3.5*inch,
                              vector_export_path: Optional[str] = None) -> str:
    """
    Create a country-level geographic chart.

    Primary: geopandas world choropleth colored by sessions.
    Fallback: horizontal bar chart of top countries.
    """
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    geo = ga_data.get('geo_data', [])
    if not geo:
        raise ValueError("ga_data contains no 'geo_data'; cannot create country chart")

    # Aggregate by country
    country_sessions = {}
    for loc in geo:
        c = loc.get('country', 'Unknown')
        country_sessions[c] = country_sessions.get(c, 0) + loc.get('sessions', 0)

    if not country_sessions:
        raise ValueError("No country-level sessions found in geo_data")

    # Try geopandas choropleth
    try:
        import geopandas as gpd

        # Try geodatasets first, then naturalearth_lowres (geopandas < 1.0)
        world = None
        try:
            import geodatasets
            world = gpd.read_file(geodatasets.get_path('naturalearth.land'))
        except (ImportError, OSError, ValueError) as exc:
            log.debug("geodatasets not available, trying geopandas built-in: %s", exc)

        if world is None:
            try:
                world = gpd.read_file(gpd.datasets.get_path('naturalearth_lowres'))
            except (OSError, ValueError, AttributeError) as exc:
                log.debug("geopandas built-in naturalearth_lowres not available: %s", exc)

        if world is not None and 'name' in world.columns:
            world['ga_sessions'] = world['name'].map(country_sessions).fillna(0)
            if world['ga_sessions'].sum() > 0:
                fig, ax = plt.subplots(figsize=(width / 72, height / 72))
                world.plot(column='ga_sessions', cmap='YlOrRd', legend=True,
                           ax=ax, edgecolor='gray', linewidth=0.3,
                           legend_kwds={'shrink': 0.5, 'label': 'Sessions'})
                ax.set_title('Sessions by Country', fontsize=11, fontweight='bold')
                ax.set_axis_off()
                plt.tight_layout()

                if vector_export_path:
                    fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                                facecolor='white', edgecolor='none')
                with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
                    plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
                    plt.close()
                    return tmp.name
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as exc:
        log.warning("Choropleth generation failed, falling back to bar chart: %s", exc)

    # Fallback: horizontal bar chart
    sorted_countries = sorted(country_sessions.items(), key=lambda x: x[1], reverse=True)[:10]
    labels = [c[0] for c in sorted_countries]
    values = [c[1] for c in sorted_countries]

    fig, ax = plt.subplots(figsize=(width / 72, height / 72))
    bar_colors = plt.cm.YlOrRd(np.linspace(0.4, 0.9, len(labels)))
    ax.barh(range(len(labels)), values, color=bar_colors)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.set_xlabel('Sessions')
    ax.set_title('Top Countries by Sessions', fontsize=11, fontweight='bold')
    ax.invert_yaxis()

    for i, val in enumerate(values):
        ax.text(val + max(values) * 0.02, i, f'{val:,}', va='center', fontsize=8)

    plt.tight_layout()

    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


def create_geo_region_chart(ga_data: Dict[str, Any], width: float = 5.5*inch,
                             height: float = 3.5*inch,
                             vector_export_path: Optional[str] = None) -> str:
    """
    Create a region/state-level geographic chart.

    Primary: US state choropleth via siege_utilities.geo.choropleth if data is US-heavy.
    Fallback: horizontal bar chart of top regions.
    """
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    geo = ga_data.get('geo_data', [])
    if not geo:
        raise ValueError("ga_data contains no 'geo_data'; cannot create region chart")

    # Aggregate by region
    region_sessions = {}
    region_users = {}
    for loc in geo:
        r = loc.get('region', 'Unknown')
        region_sessions[r] = region_sessions.get(r, 0) + loc.get('sessions', 0)
        region_users[r] = region_users.get(r, 0) + loc.get('users', 0)

    if not region_sessions:
        raise ValueError("No region-level sessions found in geo_data")

    # Try bivariate choropleth if both sessions and users are available
    try:
        import geopandas as gpd
        from siege_utilities.geo import create_bivariate_choropleth

        # Check if we have a US states shapefile
        world = None
        try:
            import geodatasets
            world = gpd.read_file(geodatasets.get_path('naturalearth.land'))
        except (ImportError, OSError, ValueError) as exc:
            log.debug("geodatasets not available, trying geopandas built-in: %s", exc)

        if world is None:
            try:
                world = gpd.read_file(gpd.datasets.get_path('naturalearth_lowres'))
            except (OSError, ValueError, AttributeError) as exc:
                log.debug("geopandas built-in naturalearth_lowres not available: %s", exc)

        # For US states, try Census TIGER
        us_states = None
        try:
            us_states_path = Path.home() / '.siege_utilities' / 'geo_data' / 'cb_us_state_20m.shp'
            if us_states_path.exists():
                us_states = gpd.read_file(us_states_path)
        except (OSError, ValueError) as exc:
            log.debug("Failed to load TIGER state shapefile: %s", exc)

        if us_states is not None and 'NAME' in us_states.columns:
            us_states['ga_sessions'] = us_states['NAME'].map(region_sessions).fillna(0)
            us_states['ga_users'] = us_states['NAME'].map(region_users).fillna(0)

            has_both = us_states['ga_sessions'].sum() > 0 and us_states['ga_users'].sum() > 0
            active = us_states[us_states['ga_sessions'] > 0]

            if has_both and len(active) >= 3:
                fig, axes = create_bivariate_choropleth(
                    active, 'ga_sessions', 'ga_users',
                    title='Sessions vs Users by State',
                    figsize=(width / 72, height / 72),
                )
                if vector_export_path:
                    fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                                facecolor='white', edgecolor='none')
                with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
                    fig.savefig(tmp.name, dpi=300, bbox_inches='tight')
                    plt.close(fig)
                    return tmp.name
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as exc:
        log.warning("Bivariate choropleth generation failed, falling back to bar chart: %s", exc)

    # Fallback: horizontal bar chart
    sorted_regions = sorted(region_sessions.items(), key=lambda x: x[1], reverse=True)[:10]
    labels = [r[0] for r in sorted_regions]
    values = [r[1] for r in sorted_regions]

    fig, ax = plt.subplots(figsize=(width / 72, height / 72))
    bar_colors = plt.cm.Greens(np.linspace(0.4, 0.9, len(labels)))
    ax.barh(range(len(labels)), values, color=bar_colors)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.set_xlabel('Sessions')
    ax.set_title('Top Regions by Sessions', fontsize=11, fontweight='bold')
    ax.invert_yaxis()

    for i, val in enumerate(values):
        ax.text(val + max(values) * 0.02, i, f'{val:,}', va='center', fontsize=8)

    plt.tight_layout()

    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


def create_geo_city_scatter(ga_data: Dict[str, Any], width: float = 5.5*inch,
                             height: float = 3.5*inch,
                             vector_export_path: Optional[str] = None) -> str:
    """
    Create a city-level scatter plot using lat/lon coordinates.

    Primary: scatter plot on a basemap if coordinates available.
    Fallback: horizontal bar chart of top cities.
    """
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    geo = ga_data.get('geo_data', [])
    if not geo:
        raise ValueError("ga_data contains no 'geo_data'; cannot create city scatter plot")

    # Check for coordinate data
    has_coords = all('lat' in loc and 'lon' in loc for loc in geo)

    if has_coords:
        try:
            lats = [loc['lat'] for loc in geo]
            lons = [loc['lon'] for loc in geo]
            sessions = [loc.get('sessions', 1) for loc in geo]
            cities = [loc.get('city', '') for loc in geo]

            fig, ax = plt.subplots(figsize=(width / 72, height / 72))

            # Try to add world basemap
            try:
                import geopandas as gpd
                world = None
                try:
                    import geodatasets
                    world = gpd.read_file(geodatasets.get_path('naturalearth.land'))
                except (ImportError, OSError, ValueError) as exc:
                    log.debug("geodatasets not available, trying geopandas built-in: %s", exc)
                if world is None:
                    try:
                        world = gpd.read_file(gpd.datasets.get_path('naturalearth_lowres'))
                    except (OSError, ValueError, AttributeError) as exc:
                        log.debug("geopandas built-in naturalearth_lowres not available: %s", exc)
                if world is not None:
                    world.plot(ax=ax, color='#E8E8E8', edgecolor='#CCCCCC', linewidth=0.3)
            except ImportError as exc:
                log.debug("geopandas not available for basemap: %s", exc)

            # Normalize sizes
            max_sessions = max(sessions) if sessions else 1
            sizes = [max(20, (s / max_sessions) * 300) for s in sessions]

            scatter = ax.scatter(lons, lats, c=sessions, s=sizes, cmap='YlOrRd',
                                 alpha=0.7, edgecolors='black', linewidth=0.5, zorder=5)

            # Label top 5 cities
            for i, city in enumerate(cities[:5]):
                ax.annotate(city, (lons[i], lats[i]), fontsize=7,
                            xytext=(5, 5), textcoords='offset points')

            plt.colorbar(scatter, ax=ax, shrink=0.5, label='Sessions')
            ax.set_title('City Traffic Distribution', fontsize=11, fontweight='bold')
            ax.set_xlabel('Longitude', fontsize=8)
            ax.set_ylabel('Latitude', fontsize=8)
            plt.tight_layout()

            if vector_export_path:
                fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                            facecolor='white', edgecolor='none')
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
                plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
                plt.close()
                return tmp.name
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as exc:
            log.warning("City scatter plot generation failed, falling back to bar chart: %s", exc)

    # Fallback: horizontal bar chart
    sorted_cities = sorted(geo, key=lambda x: x.get('sessions', 0), reverse=True)[:10]
    labels = [f"{loc['city']}, {loc.get('region', '')}" for loc in sorted_cities]
    values = [loc.get('sessions', 0) for loc in sorted_cities]

    fig, ax = plt.subplots(figsize=(width / 72, height / 72))
    bar_colors = plt.cm.Blues(np.linspace(0.4, 0.9, len(labels)))
    ax.barh(range(len(labels)), values, color=bar_colors)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.set_xlabel('Sessions')
    ax.set_title('Top Cities by Sessions', fontsize=11, fontweight='bold')
    ax.invert_yaxis()

    for i, val in enumerate(values):
        ax.text(val + max(values) * 0.02, i, f'{val:,}', va='center', fontsize=8)

    plt.tight_layout()

    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


def create_continent_donut_chart(ga_data: Dict[str, Any], width: float = 5.5*inch,
                                  height: float = 3.5*inch,
                                  vector_export_path: Optional[str] = None) -> str:
    """Create a donut chart of sessions by continent."""
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    geo = ga_data.get('geo_data', [])
    if not geo:
        raise ValueError("ga_data contains no 'geo_data'; cannot create continent donut chart")

    # Aggregate by continent
    continent_sessions = {}
    for loc in geo:
        c = loc.get('continent', 'Unknown')
        if c and c != 'Unknown':
            continent_sessions[c] = continent_sessions.get(c, 0) + loc.get('sessions', 0)

    if not continent_sessions:
        raise ValueError("No continent-level sessions found in geo_data")

    sorted_continents = sorted(continent_sessions.items(), key=lambda x: x[1], reverse=True)
    labels = [c[0] for c in sorted_continents]
    values = [c[1] for c in sorted_continents]
    chart_colors = ['#3366cc', '#dc3912', '#ff9900', '#109618', '#990099', '#0099c6', '#dd4477']

    fig, ax = plt.subplots(figsize=(width / 72, height / 72))

    wedges, texts, autotexts = ax.pie(
        values, labels=labels, autopct='%1.1f%%',
        colors=chart_colors[:len(labels)], startangle=90,
        textprops={'fontsize': 9}, pctdistance=0.8,
    )

    # Draw center circle to make it a donut
    centre_circle = plt.Circle((0, 0), 0.55, fc='white')
    ax.add_patch(centre_circle)
    ax.set_title('Sessions by Continent', fontsize=11, fontweight='bold')

    plt.tight_layout()

    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


def create_geo_summary_table(ga_data: Dict[str, Any]) -> List[List[str]]:
    """
    Create a geographic summary table showing top location at each level.

    Returns list-of-lists: [Geographic Level, Top Location, Sessions, Market Share].
    """
    geo = ga_data.get('geo_data', [])
    if not geo:
        raise ValueError("ga_data contains no 'geo_data'; cannot create geographic summary")

    total_sessions = sum(loc.get('sessions', 0) for loc in geo)
    if total_sessions == 0:
        raise ValueError("All geo_data entries have zero sessions; cannot compute market share")

    # Aggregate by country
    country_sessions = {}
    for loc in geo:
        c = loc.get('country', 'Unknown')
        country_sessions[c] = country_sessions.get(c, 0) + loc.get('sessions', 0)

    # Aggregate by region
    region_sessions = {}
    for loc in geo:
        r = loc.get('region', 'Unknown')
        region_sessions[r] = region_sessions.get(r, 0) + loc.get('sessions', 0)

    # Aggregate by city
    city_sessions = {}
    for loc in geo:
        c = loc.get('city', 'Unknown')
        city_sessions[c] = city_sessions.get(c, 0) + loc.get('sessions', 0)

    # Aggregate by continent
    continent_sessions = {}
    for loc in geo:
        c = loc.get('continent')
        if c:
            continent_sessions[c] = continent_sessions.get(c, 0) + loc.get('sessions', 0)

    headers = ['Geographic Level', 'Top Location', 'Sessions', 'Market Share']
    rows = []

    if continent_sessions:
        top = max(continent_sessions.items(), key=lambda x: x[1])
        rows.append(['Continent', top[0], f'{top[1]:,}', f'{top[1] / total_sessions * 100:.1f}%'])

    if country_sessions:
        top = max(country_sessions.items(), key=lambda x: x[1])
        rows.append(['Country', top[0], f'{top[1]:,}', f'{top[1] / total_sessions * 100:.1f}%'])

    if region_sessions:
        top = max(region_sessions.items(), key=lambda x: x[1])
        rows.append(['Region', top[0], f'{top[1]:,}', f'{top[1] / total_sessions * 100:.1f}%'])

    if city_sessions:
        top = max(city_sessions.items(), key=lambda x: x[1])
        rows.append(['City', top[0], f'{top[1]:,}', f'{top[1] / total_sessions * 100:.1f}%'])

    return [headers] + rows


def create_period_comparison_chart(ga_data: Dict[str, Any], width: float = 5.5*inch,
                                    height: float = 4.0*inch,
                                    vector_export_path: Optional[str] = None) -> str:
    """Create an overlay chart comparing current vs prior period daily traffic.

    Shows current and prior period sessions on the same axes, aligned by
    day number (not date), so periods of different lengths align from day 1.
    """
    if not MATPLOTLIB_AVAILABLE:
        raise ImportError(
            "matplotlib is required for chart generation. "
            "Install with: pip install 'siege-utilities[reporting]'"
        )

    daily = ga_data.get('daily_data', {})
    prior = ga_data.get('prior_daily_data', {})

    if not daily.get('sessions') or not prior.get('sessions'):
        raise ValueError(
            "Both 'daily_data.sessions' and 'prior_daily_data.sessions' are required "
            "for period comparison chart"
        )

    current_sessions = daily['sessions']
    prior_sessions = prior['sessions']

    # Align by day number (shorter period truncates the longer)
    n_days = min(len(current_sessions), len(prior_sessions))
    day_nums = list(range(1, n_days + 1))

    fig, ax = plt.subplots(figsize=(width / 72, height / 72), dpi=100)

    ax.plot(day_nums, current_sessions[:n_days], color='#3366cc', linewidth=2,
            label='Current Period', zorder=3)
    ax.fill_between(day_nums, current_sessions[:n_days], alpha=0.1, color='#3366cc')
    ax.plot(day_nums, prior_sessions[:n_days], color='#999999', linewidth=1.5,
            linestyle='--', label='Prior Period', alpha=0.7, zorder=2)
    ax.fill_between(day_nums, prior_sessions[:n_days], alpha=0.05, color='#999999')

    ax.set_xlabel('Day of Period', fontsize=10)
    ax.set_ylabel('Sessions', fontsize=10)
    ax.set_title('Current vs Prior Period: Daily Sessions', fontsize=12, fontweight='bold')
    ax.legend(loc='upper left', fontsize=9)
    ax.grid(True, alpha=0.3)

    # Annotate total change
    current_total = sum(current_sessions[:n_days])
    prior_total = sum(prior_sessions[:n_days])
    if prior_total > 0:
        pct_change = ((current_total - prior_total) / prior_total) * 100
        color = '#28a745' if pct_change >= 0 else '#dc3545'
        ax.annotate(f'{pct_change:+.1f}% overall',
                    xy=(0.98, 0.95), xycoords='axes fraction',
                    fontsize=11, fontweight='bold', color=color,
                    ha='right', va='top',
                    bbox=dict(boxstyle='round,pad=0.3', facecolor='white', edgecolor=color, alpha=0.8))

    plt.tight_layout()

    if vector_export_path:
        fig.savefig(vector_export_path, format='svg', bbox_inches='tight',
                    facecolor='white', edgecolor='none')
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        plt.savefig(tmp.name, dpi=300, bbox_inches='tight')
        plt.close()
        return tmp.name


# ── GA Term Definitions (for footnotes) ──

GA_TERM_DEFINITIONS = {
    'sessions': 'A session is a group of interactions on your website within a given time frame. A single user can have multiple sessions.',
    'users': 'The number of unique visitors to your website during the reporting period.',
    'bounce_rate': 'The percentage of single-page sessions where the user left without interacting further.',
    'pageviews': 'The total number of pages viewed, including repeated views of a single page.',
    'avg_session_duration': 'The average length of a session, measured from first to last interaction.',
    'pages_per_session': 'The average number of pages viewed during a session.',
    'medium': 'The general category of the traffic source (e.g., organic, referral, cpc, direct).',
    'source': 'The specific origin of traffic (e.g., Google, Facebook, newsletter).',
}


def create_footnote_paragraph(terms: List[str], styles_obj=None) -> Optional[Paragraph]:
    """Create a footnote paragraph explaining GA terms used in a table section.

    Args:
        terms: List of term keys from GA_TERM_DEFINITIONS to include.
        styles_obj: ReportLab stylesheet (uses default if None).

    Returns:
        A Paragraph flowable with term definitions, or None if no terms match.
    """
    definitions = []
    for term in terms:
        defn = GA_TERM_DEFINITIONS.get(term)
        if defn:
            label = term.replace('_', ' ').title()
            definitions.append(f"<b>{_escape_paragraph(label)}:</b> {_escape_paragraph(defn)}")

    if not definitions:
        return None

    if styles_obj and hasattr(styles_obj, 'get'):
        footnote_style = styles_obj.get('Footnote', ParagraphStyle(
            'Footnote', fontSize=7, leading=9, spaceBefore=6, spaceAfter=10,
            textColor=colors.HexColor('#666666'), leftIndent=10,
        ))
    else:
        footnote_style = ParagraphStyle(
            'Footnote', fontSize=7, leading=9, spaceBefore=6, spaceAfter=10,
            textColor=colors.HexColor('#666666'), leftIndent=10,
        )
    text = " | ".join(definitions)
    return Paragraph(text, footnote_style)


def generate_insights(ga_data: Dict[str, Any]) -> List[str]:
    """Generate automated insights from the data."""
    insights = []

    changes = ga_data['changes']
    totals = ga_data['totals']
    sources = ga_data['traffic_sources']
    devices = ga_data['devices']

    # User growth insight
    if changes['users'] is not None and changes['users'] > 0:
        insights.append(f"User traffic increased by {changes['users']:.1f}% compared to the prior period, "
                       "indicating positive growth momentum.")
    elif changes['users'] is not None and changes['users'] < 0:
        insights.append(f"User traffic decreased by {abs(changes['users']):.1f}% compared to the prior period. "
                       "Consider reviewing marketing efforts and content strategy.")

    # Bounce rate insight (none when the period had no sessions to rate)
    bounce_rate = totals['avg_bounce_rate']
    if bounce_rate is not None and bounce_rate < 40:
        insights.append(f"The bounce rate of {bounce_rate:.1f}% is excellent, "
                       "indicating strong user engagement with your content.")
    elif bounce_rate is not None and bounce_rate > 60:
        insights.append(f"The bounce rate of {bounce_rate:.1f}% is higher than optimal. "
                       "Consider improving page load times and content relevance.")

    # Traffic source insight
    total_sessions = totals['sessions']
    if sources and total_sessions > 0:
        top_source = max(sources, key=lambda x: x['sessions'])
        insights.append(f"'{top_source['source'].title()}' is the primary traffic driver, "
                       f"contributing {top_source['sessions']:,} sessions ({top_source['sessions']/total_sessions*100:.1f}% of total).")

    # Device insight
    mobile = next((d for d in devices if d['device'] == 'mobile'), None)
    if mobile and total_sessions > 0:
        mobile_pct = mobile['sessions'] / total_sessions * 100
        if mobile_pct > 50:
            insights.append(f"Mobile traffic accounts for {mobile_pct:.1f}% of sessions. "
                           "Ensure your site provides an excellent mobile experience.")

    # Session duration insight
    if totals['avg_session_duration'] > 120:
        insights.append(f"Average session duration of {totals['avg_session_duration']:.0f} seconds "
                       f"indicates users are engaging deeply with your content.")

    return insights


def generate_recommendations(ga_data: Dict[str, Any]) -> List[str]:
    """Generate actionable recommendations from the data."""
    recommendations = []

    totals = ga_data['totals']
    sources = ga_data['traffic_sources']
    pages = ga_data['top_pages']
    devices = ga_data['devices']

    # Bounce rate recommendations (none when the period had no sessions)
    bounce_rate = totals['avg_bounce_rate']
    if bounce_rate is not None and bounce_rate > 50:
        recommendations.append("Reduce bounce rate by improving page load speed, "
                              "adding compelling above-the-fold content, and ensuring clear CTAs.")

    # Traffic source recommendations
    organic = next((s for s in sources if s['source'] == 'organic'), None)
    if organic and totals['sessions'] > 0 and organic['sessions'] / totals['sessions'] < 0.40:
        recommendations.append("Invest in SEO to increase organic traffic share. "
                              "Focus on keyword research and content optimization.")

    # Mobile optimization
    mobile = next((d for d in devices if d['device'] == 'mobile'), None)
    if mobile and mobile['bounce_rate'] > 50:
        recommendations.append(f"Mobile bounce rate ({mobile['bounce_rate']:.1f}%) is high. "
                              f"Prioritize mobile UX improvements and page speed optimization.")

    # Content recommendations
    if pages:
        high_bounce_pages = [p for p in pages if p['bounce_rate'] > 55]
        if high_bounce_pages:
            recommendations.append(f"Review content on pages with high bounce rates "
                                  f"(e.g., {high_bounce_pages[0]['page']}). "
                                  f"Consider adding related content links and clearer navigation.")

    # Engagement recommendations
    if totals['pages_per_session'] < 2.5:
        recommendations.append("Increase pages per session by improving internal linking, "
                              "adding related content sections, and implementing content recommendations.")

    return recommendations


def generate_ga_report_pdf(ga_data: Dict[str, Any], output_path: str,
                           client_name: str = "Demo Client",
                           report_title: str = "Google Analytics Performance Report",
                           branding_key: Optional[str] = None,
                           prepared_by: str = "Siege Analytics",
                           vector_export_dir: Optional[str] = None,
                           raster_export_dir: Optional[str] = None,
                           client_logo_path: Optional[str] = None,
                           company_logo_path: Optional[str] = None) -> None:
    """
    Generate a comprehensive Google Analytics PDF report with professional styling.

    Produces a multi-section report including executive summary, KPI dashboard,
    traffic trends, source analysis, geographic data, longitudinal YoY comparison,
    best/worst day analysis, and actionable recommendations.

    Args:
        ga_data: Google Analytics data dictionary (from generate_sample_ga_data or fetch_real_ga4_data)
        output_path: Output PDF file path
        client_name: Client name for branding
        report_title: Report title
        branding_key: Optional ClientBrandingManager template key (e.g., 'hillcrest', 'siege_analytics')
        prepared_by: Name of report preparer
        vector_export_dir: If provided, save SVG copies of all charts to this directory
            for designer handoff (InDesign/Illustrator).
        raster_export_dir: If provided, save high-resolution PNG copies of all charts
            to this directory for traditional use (presentations, web, social media).
        client_logo_path: Path to client logo image for the cover page (upper right).
        company_logo_path: Path to company/agency logo for the cover page footer.

    Raises:
        ImportError: If ReportLab is not installed.
        OSError: If file I/O fails.
    """
    if not REPORTLAB_AVAILABLE:
        raise ImportError("ReportLab not available - cannot generate PDF (pip install reportlab)")

    # Load branding colors
    primary_color = '#1E3A5F'
    secondary_color = '#2E7D32'
    if branding_key:
        try:
            from siege_utilities.reporting.client_branding import ClientBrandingManager
            mgr = ClientBrandingManager()
            branding = mgr.get_client_branding(branding_key)
            if branding:
                primary_color = branding.get('colors', {}).get('primary', primary_color)
                secondary_color = branding.get('colors', {}).get('secondary', secondary_color)
                client_name = branding.get('name', client_name)
                prepared_by = branding.get('footer', {}).get('left_text', f"Prepared by: {prepared_by}").replace('Prepared by: ', '')
        except (ImportError, LookupError, ValueError, KeyError, AttributeError) as e:
            log.debug(f"Could not load branding '{branding_key}': {e}")

    date_range = ga_data['date_range']
    totals = ga_data['totals']
    changes = ga_data['changes']

    # Header/footer callback
    def _header_footer(canvas_obj, doc_obj):
        canvas_obj.saveState()
        canvas_obj.setFont('Helvetica-Bold', 8)
        canvas_obj.setFillColor(colors.HexColor(primary_color))
        canvas_obj.drawString(0.75*inch, letter[1] - 0.4*inch, report_title)
        canvas_obj.setFont('Helvetica', 7)
        canvas_obj.setFillColor(colors.HexColor('#666666'))
        canvas_obj.drawString(0.75*inch, letter[1] - 0.52*inch, f"{client_name}  |  {date_range['start']} to {date_range['end']}")
        # Footer
        canvas_obj.setFont('Helvetica', 7)
        canvas_obj.drawString(0.75*inch, 0.4*inch, f"Page {doc_obj.page}")
        canvas_obj.drawRightString(letter[0] - 0.75*inch, 0.4*inch, prepared_by)
        canvas_obj.restoreState()

    # Create document with room for header/footer
    doc = SimpleDocTemplate(
        output_path,
        pagesize=letter,
        rightMargin=0.75*inch,
        leftMargin=0.75*inch,
        topMargin=0.85*inch,
        bottomMargin=0.7*inch
    )

    styles = getSampleStyleSheet()

    # Branding-aware styles
    title_style = ParagraphStyle(
        'CustomTitle', parent=styles['Title'],
        fontSize=28, spaceAfter=8, alignment=TA_CENTER,
        textColor=colors.HexColor(primary_color), fontName='Helvetica-Bold'
    )
    subtitle_style = ParagraphStyle(
        'CustomSubtitle', parent=styles['Normal'],
        fontSize=14, alignment=TA_CENTER, textColor=colors.HexColor('#666666'),
        spaceAfter=20
    )
    heading_style = ParagraphStyle(
        'CustomHeading', parent=styles['Heading1'],
        fontSize=16, spaceBefore=20, spaceAfter=10,
        textColor=colors.HexColor(primary_color)
    )
    subheading_style = ParagraphStyle(
        'CustomSubheading', parent=styles['Heading2'],
        fontSize=13, spaceBefore=15, spaceAfter=8,
        textColor=colors.HexColor('#34495e')
    )
    body_style = ParagraphStyle(
        'CustomBody', parent=styles['Normal'],
        fontSize=10, leading=14, spaceBefore=6, spaceAfter=6
    )
    bullet_style = ParagraphStyle(
        'CustomBullet', parent=styles['Normal'],
        fontSize=10, leading=14, leftIndent=20, bulletIndent=10,
        spaceBefore=3, spaceAfter=3
    )
    details_style = ParagraphStyle(
        'Details', parent=styles['Normal'],
        fontSize=11, spaceAfter=6, alignment=TA_LEFT
    )

    # Standard table styles
    primary_table_style = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(primary_color)),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#F8F9FA')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E9ECEF')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#F8F9FA'), colors.white]),
    ]

    green_table_style = list(primary_table_style)
    green_table_style[0] = ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(secondary_color))

    story = []

    # ── TITLE PAGE ──
    # Client logo (upper right)
    if client_logo_path and Path(client_logo_path).exists():
        _logo_path = client_logo_path
        # ReportLab can't render SVG directly; convert to PNG first
        if Path(client_logo_path).suffix.lower() == '.svg':
            try:
                import cairosvg
                _tmp_logo = tempfile.NamedTemporaryFile(suffix='.png', delete=False)
                _tmp_logo.close()
                cairosvg.svg2png(url=str(Path(client_logo_path).resolve()),
                                write_to=_tmp_logo.name, output_width=300)
                _logo_path = _tmp_logo.name
            except ImportError:
                log.debug("cairosvg not installed; skipping SVG logo (install cairosvg for SVG support)")
                _logo_path = None
            except (OSError, ValueError, TypeError) as e:
                log.debug(f"Could not convert SVG logo: {e}")
                _logo_path = None
        if _logo_path:
            logo_img = RLImage(_logo_path, width=1.5*inch, height=1.0*inch)
            logo_img.hAlign = 'RIGHT'
            story.append(logo_img)
        story.append(Spacer(1, 0.5*inch))
    else:
        story.append(Spacer(1, 1.5*inch))

    story.append(Paragraph(_escape_paragraph(client_name), title_style))
    story.append(Paragraph("Comprehensive Website Performance Analysis", subtitle_style))
    story.append(Spacer(1, 0.3*inch))
    story.append(Paragraph(_escape_paragraph(report_title), ParagraphStyle(
        'ReportTitle', parent=styles['Heading1'],
        fontSize=20, alignment=TA_CENTER, fontName='Helvetica-Bold'
    )))
    story.append(Spacer(1, 0.5*inch))
    story.append(Paragraph(f"<b>Report Date:</b> {datetime.now().strftime('%B %d, %Y')}", details_style))
    story.append(Paragraph(f"<b>Period Covered:</b> {_escape_paragraph(date_range['start'])} to {_escape_paragraph(date_range['end'])}", details_style))
    story.append(Paragraph(f"<b>Prepared By:</b> {_escape_paragraph(prepared_by)}", details_style))
    data_source = ga_data.get('data_source', 'sample')
    story.append(Paragraph(f"<b>Data Source:</b> {'GA4 API (Live)' if data_source == 'ga4_api' else 'Sample Data'}", details_style))

    # Company logo (bottom of title page)
    if company_logo_path and Path(company_logo_path).exists():
        story.append(Spacer(1, 1.0*inch))
        company_logo = RLImage(company_logo_path, width=1.2*inch, height=0.6*inch)
        company_logo.hAlign = 'RIGHT'
        story.append(company_logo)
    story.append(PageBreak())

    # ── TABLE OF CONTENTS ──
    story.append(Paragraph("Table of Contents", heading_style))
    story.append(Spacer(1, 12))
    toc_items = [
        "1. Executive Summary",
        "2. Key Performance Indicators",
        "3. Traffic Trends",
        "4. Traffic Sources Analysis",
        "5. Device Analysis",
        "6. Top Pages Performance",
        "7. Geographic Distribution",
        "    7.1 Country Analysis",
        "    7.2 Regional Analysis",
        "    7.3 City Analysis",
        "    7.4 Continental Analysis",
        "    7.5 Geographic Summary",
    ]
    next_section = 8
    if ga_data.get('prior_daily_data', {}).get('sessions'):
        toc_items.append(f"{next_section}. Period-over-Period Comparison")
        next_section += 1
    if ga_data.get('longitudinal'):
        toc_items.append(f"{next_section}. Year-over-Year Analysis")
        next_section += 1
    if ga_data.get('best_day'):
        toc_items.append(f"{next_section}. Performance Highlights")
        next_section += 1
    toc_items.append(f"{next_section}. Key Insights")
    next_section += 1
    toc_items.append(f"{next_section}. Recommendations")
    next_section += 1
    toc_items.append("")
    toc_items.append("APPENDICES")
    toc_items.append("    A. Complete Daily Performance Data")
    toc_items.append("    B. Complete Traffic Sources Data")
    toc_items.append("    C. Complete Device Category Data")
    toc_items.append("    D. Complete Geographic Data")

    toc_style = ParagraphStyle(
        'TOC', parent=styles['Normal'], fontSize=12, spaceBefore=4, spaceAfter=4,
        leftIndent=20
    )
    for item in toc_items:
        story.append(Paragraph(item, toc_style))
    story.append(PageBreak())

    # ── 1. EXECUTIVE SUMMARY ──
    story.append(Paragraph("1. Executive Summary", heading_style))
    summary_text = (
        f"This report provides a comprehensive analysis of website performance for the period "
        f"{_escape_paragraph(date_range['start'])} to {_escape_paragraph(date_range['end'])}. During this period, the website received "
        f"<b>{totals['users']:,}</b> unique users and <b>{totals['sessions']:,}</b> sessions."
    )
    if changes['users'] is not None:
        summary_text += f" Users changed by <b>{changes['users']:+.1f}%</b> compared to the prior period."
    else:
        summary_text += " Prior-period user comparison: N/A."
    story.append(Paragraph(summary_text, body_style))
    story.append(Spacer(1, 8))
    summary_text2 = (
        "Key performance indicators show an average bounce rate of "
        f"<b>{_format_optional(totals['avg_bounce_rate'], '.1f', '%')}</b> "
        f"and average session duration of <b>{totals['avg_session_duration']:.0f} seconds</b>. "
        f"Users viewed an average of <b>{totals['pages_per_session']:.1f} pages</b> per session."
    )
    story.append(Paragraph(summary_text2, body_style))
    story.append(Spacer(1, 15))

    # Key Performance Highlights table
    avg_daily = totals['sessions'] / max(1, len(ga_data['daily_data']['sessions']))
    kph_data = [
        ["Metric", "Value", "Details"],
        ["Total Sessions", f"{totals['sessions']:,}", f"Average: {avg_daily:.0f} per day"],
        ["Total Users", f"{totals['users']:,}", "Unique visitors"],
        ["Total Pageviews", f"{totals['pageviews']:,}", f"{totals['pages_per_session']:.1f} pages/session"],
        ["Avg Bounce Rate", _format_optional(totals['avg_bounce_rate'], '.1f', '%'),
         _format_optional(changes['bounce_rate'], '+.1f', ' pts vs prior')],
        ["Avg Session Duration", f"{totals['avg_session_duration']:.0f}s", _format_optional(changes['duration'], '+.1f', '% vs prior')],
    ]
    if ga_data.get('best_day'):
        kph_data.append(["Best Day", f"{ga_data['best_day']['sessions']:,} sessions", ga_data['best_day']['date']])
    if ga_data.get('worst_day'):
        kph_data.append(["Lowest Day", f"{ga_data['worst_day']['sessions']:,} sessions", ga_data['worst_day']['date']])

    kph_table = Table(kph_data, colWidths=[2*inch, 1.5*inch, 2.8*inch])
    kph_table.setStyle(TableStyle(primary_table_style))
    story.append(kph_table)
    fn = create_footnote_paragraph(['sessions', 'users', 'bounce_rate', 'pageviews', 'avg_session_duration'])
    if fn:
        story.append(fn)
    story.append(Spacer(1, 20))

    # ── 2. KPI DASHBOARD ──
    story.append(Paragraph("2. Key Performance Indicators", heading_style))
    story.extend(create_kpi_dashboard(ga_data))
    story.append(PageBreak())

    # Resolve export paths
    _vec_dir = Path(vector_export_dir) if vector_export_dir else None
    if _vec_dir:
        _vec_dir.mkdir(parents=True, exist_ok=True)
        log.info(f"Vector chart export enabled: {_vec_dir}")

    _ras_dir = Path(raster_export_dir) if raster_export_dir else None
    if _ras_dir:
        _ras_dir.mkdir(parents=True, exist_ok=True)
        log.info(f"Raster chart export enabled: {_ras_dir}")

    def _save_raster(chart_path: Optional[str], name: str) -> None:
        """Copy a chart's temp PNG to the raster export directory."""
        if _ras_dir and chart_path and Path(chart_path).exists():
            import shutil
            dest = _ras_dir / f"{name}.png"
            shutil.copy2(chart_path, dest)
            log.info(f"Saved raster chart: {dest}")

    # ── 3. TRAFFIC TRENDS ──
    story.append(Paragraph("3. Traffic Trends", heading_style))
    trend_chart = create_traffic_trend_chart(
        ga_data,
        vector_export_path=str(_vec_dir / 'traffic_trends.svg') if _vec_dir else None,
    )
    _save_raster(trend_chart, 'traffic_trends')
    if trend_chart:
        story.append(RLImage(trend_chart, width=5.5*inch, height=3.5*inch))
        story.append(Spacer(1, 12))
    else:
        story.append(Paragraph("Traffic trend chart unavailable (matplotlib not installed).", body_style))
    story.append(PageBreak())

    # ── 4. TRAFFIC SOURCES ──
    story.append(Paragraph("4. Traffic Sources Analysis", heading_style))
    source_chart = create_traffic_sources_chart(
        ga_data,
        vector_export_path=str(_vec_dir / 'traffic_sources.svg') if _vec_dir else None,
    )
    _save_raster(source_chart, 'traffic_sources')
    if source_chart:
        story.append(RLImage(source_chart, width=5.5*inch, height=3.5*inch))
        story.append(Spacer(1, 12))

    source_table_data = create_traffic_sources_table(ga_data)
    # Heatmap the sessions column (index 2)
    source_table = Table(source_table_data, colWidths=[1.2*inch, 1*inch, 1*inch, 1*inch, 1*inch, 1.2*inch])
    source_table.setStyle(create_heatmapped_table_style(
        source_table_data, value_column_index=2,
        base_style=primary_table_style, color_scheme='blue'
    ))
    story.append(source_table)
    fn = create_footnote_paragraph(['source', 'medium', 'sessions', 'bounce_rate'])
    if fn:
        story.append(fn)
    story.append(Spacer(1, 20))

    # ── 5. DEVICE ANALYSIS ──
    story.append(Paragraph("5. Device Analysis", heading_style))
    device_chart = create_device_breakdown_chart(
        ga_data,
        vector_export_path=str(_vec_dir / 'device_breakdown.svg') if _vec_dir else None,
    )
    _save_raster(device_chart, 'device_breakdown')
    if device_chart:
        story.append(RLImage(device_chart, width=5.5*inch, height=3.5*inch))
    else:
        story.append(Paragraph("Device analysis chart unavailable (matplotlib not installed).", body_style))
    story.append(PageBreak())

    # ── 6. TOP PAGES ──
    story.append(Paragraph("6. Top Pages Performance", heading_style))
    pages_table_data = create_top_pages_table(ga_data)
    pages_table = Table(pages_table_data, colWidths=[2.2*inch, 0.9*inch, 0.9*inch, 0.8*inch, 0.9*inch, 0.8*inch])
    pages_table.setStyle(create_heatmapped_table_style(
        pages_table_data, value_column_index=1,
        base_style=[
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(primary_color)),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 9),
            ('FONTSIZE', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#bdc3c7')),
        ],
        color_scheme='blue'
    ))
    story.append(pages_table)
    story.append(Spacer(1, 20))

    # ── 7. GEOGRAPHIC DISTRIBUTION ──
    story.append(Paragraph("7. Geographic Distribution", heading_style))

    # 7.1 Country Analysis
    story.append(Paragraph("7.1 Country Analysis", subheading_style))
    country_chart = create_geo_country_chart(
        ga_data,
        vector_export_path=str(_vec_dir / 'geo_country.svg') if _vec_dir else None,
    )
    _save_raster(country_chart, 'geo_country')
    if country_chart:
        story.append(RLImage(country_chart, width=5.5*inch, height=3.5*inch))
        story.append(Spacer(1, 8))

    # Country heatmapped table
    geo = ga_data.get('geo_data', [])
    country_sessions = {}
    for loc in geo:
        c = loc.get('country', 'Unknown')
        country_sessions[c] = country_sessions.get(c, 0) + loc.get('sessions', 0)
    if country_sessions:
        total_geo_sessions = sum(country_sessions.values())
        country_table_data = [['Country', 'Sessions', '% of Total']]
        for country, sessions in sorted(country_sessions.items(), key=lambda x: x[1], reverse=True):
            pct = (sessions / total_geo_sessions * 100) if total_geo_sessions else 0
            country_table_data.append([country, f'{sessions:,}', f'{pct:.1f}%'])
        country_table = Table(country_table_data, colWidths=[2.5*inch, 1.5*inch, 1.5*inch])
        country_table.setStyle(create_heatmapped_table_style(
            country_table_data, value_column_index=1,
            base_style=green_table_style, color_scheme='green'
        ))
        story.append(country_table)
    story.append(Spacer(1, 12))

    # 7.2 Regional Analysis
    story.append(Paragraph("7.2 Regional Analysis", subheading_style))
    region_chart = create_geo_region_chart(
        ga_data,
        vector_export_path=str(_vec_dir / 'geo_region.svg') if _vec_dir else None,
    )
    _save_raster(region_chart, 'geo_region')
    if region_chart:
        story.append(RLImage(region_chart, width=5.5*inch, height=3.5*inch))
        story.append(Spacer(1, 8))

    region_sessions = {}
    for loc in geo:
        r = loc.get('region', 'Unknown')
        region_sessions[r] = region_sessions.get(r, 0) + loc.get('sessions', 0)
    if region_sessions:
        total_region = sum(region_sessions.values())
        region_table_data = [['Region', 'Sessions', '% of Total']]
        for region, sessions in sorted(region_sessions.items(), key=lambda x: x[1], reverse=True):
            pct = (sessions / total_region * 100) if total_region else 0
            region_table_data.append([region, f'{sessions:,}', f'{pct:.1f}%'])
        region_table = Table(region_table_data, colWidths=[2.5*inch, 1.5*inch, 1.5*inch])
        region_table.setStyle(create_heatmapped_table_style(
            region_table_data, value_column_index=1,
            base_style=green_table_style, color_scheme='green'
        ))
        story.append(region_table)
    story.append(PageBreak())

    # 7.3 City Analysis
    story.append(Paragraph("7.3 City Analysis", subheading_style))
    city_chart = create_geo_city_scatter(
        ga_data,
        vector_export_path=str(_vec_dir / 'geo_city.svg') if _vec_dir else None,
    )
    _save_raster(city_chart, 'geo_city')
    if city_chart:
        story.append(RLImage(city_chart, width=5.5*inch, height=3.5*inch))
        story.append(Spacer(1, 8))

    # City heatmapped table (original geo table)
    geo_table_data = create_geo_table(ga_data)
    geo_table = Table(geo_table_data, colWidths=[1.8*inch, 1.5*inch, 1.2*inch, 1.2*inch])
    geo_table.setStyle(create_heatmapped_table_style(
        geo_table_data, value_column_index=2,
        base_style=green_table_style, color_scheme='green'
    ))
    story.append(geo_table)
    story.append(PageBreak())

    # 7.4 Continental Analysis
    story.append(Paragraph("7.4 Continental Analysis", subheading_style))
    continent_chart = create_continent_donut_chart(
        ga_data,
        vector_export_path=str(_vec_dir / 'geo_continent.svg') if _vec_dir else None,
    )
    _save_raster(continent_chart, 'geo_continent')
    if continent_chart:
        story.append(RLImage(continent_chart, width=5.5*inch, height=3.5*inch))
        story.append(Spacer(1, 8))

    continent_sessions = {}
    for loc in geo:
        c = loc.get('continent')
        if c:
            continent_sessions[c] = continent_sessions.get(c, 0) + loc.get('sessions', 0)
    if continent_sessions:
        total_cont = sum(continent_sessions.values())
        cont_table_data = [['Continent', 'Sessions', '% of Total']]
        for cont, sessions in sorted(continent_sessions.items(), key=lambda x: x[1], reverse=True):
            pct = (sessions / total_cont * 100) if total_cont else 0
            cont_table_data.append([cont, f'{sessions:,}', f'{pct:.1f}%'])
        cont_table = Table(cont_table_data, colWidths=[2.5*inch, 1.5*inch, 1.5*inch])
        cont_table.setStyle(create_heatmapped_table_style(
            cont_table_data, value_column_index=1,
            base_style=green_table_style, color_scheme='green'
        ))
        story.append(cont_table)
    story.append(Spacer(1, 12))

    # 7.5 Geographic Summary
    story.append(Paragraph("7.5 Geographic Summary", subheading_style))
    geo_summary_data = create_geo_summary_table(ga_data)
    if geo_summary_data:
        summary_table = Table(geo_summary_data, colWidths=[1.5*inch, 2*inch, 1.2*inch, 1.3*inch])
        summary_table.setStyle(TableStyle(primary_table_style))
        story.append(summary_table)
    story.append(PageBreak())

    # ── PERIOD-OVER-PERIOD COMPARISON (if prior daily data available) ──
    pop_section = 8
    has_pop = bool(ga_data.get('prior_daily_data', {}).get('sessions'))
    if has_pop:
        story.append(Paragraph(f"{pop_section}. Period-over-Period Comparison", heading_style))
        story.append(Paragraph(
            "Daily sessions for the current period compared against the equivalent prior period.",
            body_style
        ))
        story.append(Spacer(1, 10))

        pop_chart = create_period_comparison_chart(
            ga_data,
            vector_export_path=str(_vec_dir / 'period_comparison.svg') if _vec_dir else None,
        )
        _save_raster(pop_chart, 'period_comparison')
        if pop_chart:
            story.append(RLImage(pop_chart, width=5.5*inch, height=4.0*inch))
            story.append(Spacer(1, 8))

        # Summary table
        prior_p = ga_data.get('prior_period', {})
        pop_table_data = [
            ['Metric', 'Current Period', 'Prior Period', 'Change'],
            # A prior value the data does not carry is N/A, never a fabricated 0.
            ['Sessions', f"{totals['sessions']:,}", _format_optional(prior_p.get('sessions'), ','),
             _format_optional(changes['sessions'], '+.1f', '%')],
            ['Users', f"{totals['users']:,}", _format_optional(prior_p.get('users'), ','),
             _format_optional(changes['users'], '+.1f', '%')],
            ['Bounce Rate', _format_optional(totals['avg_bounce_rate'], '.1f', '%'),
             _format_optional(prior_p.get('avg_bounce_rate'), '.1f', '%'),
             _format_optional(changes['bounce_rate'], '+.1f', ' pts')],
            ['Avg Duration', f"{totals['avg_session_duration']:.0f}s",
             _format_optional(prior_p.get('avg_session_duration'), '.0f', 's'),
             _format_optional(changes['duration'], '+.1f', '%')],
        ]
        pop_table = Table(pop_table_data, colWidths=[1.5*inch, 1.5*inch, 1.5*inch, 1.5*inch])
        pop_table.setStyle(TableStyle(primary_table_style))
        story.append(pop_table)
        fn = create_footnote_paragraph(['sessions', 'users', 'bounce_rate', 'avg_session_duration'])
        if fn:
            story.append(fn)
        story.append(PageBreak())

    # ── YEAR-OVER-YEAR ANALYSIS (if available) ──
    yoy_section = (pop_section + 1) if has_pop else pop_section
    longitudinal = ga_data.get('longitudinal', {})
    if longitudinal:
        story.append(Paragraph(f"{yoy_section}. Year-over-Year Analysis", heading_style))
        story.append(Paragraph(
            "Longitudinal comparison of website performance across years.",
            body_style
        ))
        story.append(Spacer(1, 10))

        yoy_header = ["Year", "Sessions", "Users", "Pageviews", "Growth Rate"]
        yoy_rows = []
        years_sorted = sorted(longitudinal.keys())
        prev_sessions = None
        for year in years_sorted:
            year_data = longitudinal[year]
            sessions = year_data['sessions']
            growth = "Baseline"
            if prev_sessions and prev_sessions > 0:
                rate = ((sessions - prev_sessions) / prev_sessions) * 100
                growth = f"{rate:+.1f}%"
            yoy_rows.append([
                year if year == years_sorted[-1] else year,
                f"{sessions:,}",
                f"{year_data['users']:,}",
                f"{year_data['pageviews']:,}",
                growth,
            ])
            prev_sessions = sessions

        yoy_table_data = [yoy_header] + yoy_rows
        yoy_table = Table(yoy_table_data, colWidths=[1.2*inch, 1.4*inch, 1.4*inch, 1.4*inch, 1.2*inch])
        yoy_table.setStyle(create_heatmapped_table_style(
            yoy_table_data, value_column_index=1,
            base_style=green_table_style, color_scheme='green'
        ))
        story.append(yoy_table)
        story.append(Spacer(1, 20))

    # ── PERFORMANCE HIGHLIGHTS (best/worst) ──
    best_day = ga_data.get('best_day')
    worst_day = ga_data.get('worst_day')
    best_week = ga_data.get('best_week')
    worst_week = ga_data.get('worst_week')
    if best_day or best_week:
        highlight_section = yoy_section + (1 if longitudinal else 0)
        story.append(Paragraph(f"{highlight_section}. Performance Highlights", heading_style))

        highlights = [["Metric", "Value", "Details"]]
        if best_day:
            highlights.append(["Best Day", f"{best_day['sessions']:,} sessions", best_day['date']])
        if worst_day:
            highlights.append(["Lowest Day", f"{worst_day['sessions']:,} sessions", worst_day['date']])
        if best_week:
            highlights.append(["Best Week", f"{best_week['sessions']:,} sessions", f"Week {best_week['week']}"])
        if worst_week:
            highlights.append(["Lowest Week", f"{worst_week['sessions']:,} sessions", f"Week {worst_week['week']}"])

        hl_table = Table(highlights, colWidths=[2*inch, 2*inch, 2.3*inch])
        hl_table.setStyle(TableStyle(primary_table_style))
        story.append(hl_table)
        story.append(Spacer(1, 20))
        story.append(PageBreak())

    if not (best_day or best_week):
        story.append(PageBreak())

    # ── INSIGHTS ──
    insights_num = yoy_section + (1 if longitudinal else 0) + (1 if (best_day or best_week) else 0)
    story.append(Paragraph(f"{insights_num}. Key Insights", heading_style))
    insights = generate_insights(ga_data)
    for insight in insights:
        story.append(Paragraph(f"-- {_escape_paragraph(insight)}", bullet_style))
    story.append(Spacer(1, 20))

    # ── RECOMMENDATIONS ──
    story.append(Paragraph(f"{insights_num + 1}. Recommendations", heading_style))
    recommendations = generate_recommendations(ga_data)
    for i, rec in enumerate(recommendations, 1):
        story.append(Paragraph(f"<b>{i}.</b> {_escape_paragraph(rec)}", bullet_style))
    story.append(Spacer(1, 30))

    # ── APPENDICES ──
    appendix_table_style = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(primary_color)),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
        ('FONTSIZE', (0, 1), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
        ('TOPPADDING', (0, 1), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 3),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E9ECEF')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#F8F9FA'), colors.white]),
    ]

    story.append(PageBreak())
    story.append(Paragraph("APPENDICES", heading_style))
    story.append(Spacer(1, 12))

    # Appendix A: Complete Daily Performance Data
    story.append(Paragraph("Appendix A: Complete Daily Performance Data", subheading_style))
    daily = ga_data['daily_data']
    daily_table_data = [['Date', 'Sessions', 'Users', 'Pageviews', 'Bounce Rate', 'Avg Duration']]
    # Sort by sessions descending
    daily_rows = list(zip(
        daily['dates'], daily['sessions'], daily['users'],
        daily['pageviews'], daily['bounce_rate'], daily['avg_duration']
    ))
    daily_rows.sort(key=lambda x: x[1], reverse=True)
    for date, sessions, users, pvs, bounce, duration in daily_rows:
        daily_table_data.append([
            date, f'{sessions:,}', f'{users:,}', f'{pvs:,}',
            f'{bounce:.1f}%', f'{duration:.0f}s'
        ])
    daily_app_table = Table(daily_table_data, colWidths=[1.2*inch, 0.9*inch, 0.9*inch, 0.9*inch, 1*inch, 1*inch])
    daily_app_table.setStyle(TableStyle(appendix_table_style))
    story.append(daily_app_table)
    story.append(PageBreak())

    # Appendix B: Complete Traffic Sources Data
    story.append(Paragraph("Appendix B: Complete Traffic Sources Data", subheading_style))
    sources = ga_data['traffic_sources']
    total_src_sessions = sum(s['sessions'] for s in sources)
    src_table_data = [['Source', 'Medium', 'Sessions', '% of Total', 'Bounce Rate', 'Avg Duration']]
    for src in sorted(sources, key=lambda x: x['sessions'], reverse=True):
        pct = (src['sessions'] / total_src_sessions * 100) if total_src_sessions else 0
        src_table_data.append([
            src['source'], src['medium'], f"{src['sessions']:,}",
            f'{pct:.1f}%', f"{src['bounce_rate']:.1f}%", f"{src['avg_duration']:.1f}s"
        ])
    src_app_table = Table(src_table_data, colWidths=[1.2*inch, 0.9*inch, 0.9*inch, 0.8*inch, 1*inch, 1*inch])
    src_app_table.setStyle(TableStyle(appendix_table_style))
    story.append(src_app_table)
    story.append(PageBreak())

    # Appendix C: Complete Device Category Data
    story.append(Paragraph("Appendix C: Complete Device Category Data", subheading_style))
    devices = ga_data['devices']
    total_dev_sessions = sum(d['sessions'] for d in devices)
    dev_table_data = [['Device', 'Sessions', '% of Total', 'Bounce Rate']]
    for dev in sorted(devices, key=lambda x: x['sessions'], reverse=True):
        pct = (dev['sessions'] / total_dev_sessions * 100) if total_dev_sessions else 0
        dev_table_data.append([
            dev['device'].title(), f"{dev['sessions']:,}",
            f'{pct:.1f}%', f"{dev['bounce_rate']:.1f}%"
        ])
    dev_app_table = Table(dev_table_data, colWidths=[1.5*inch, 1.5*inch, 1.5*inch, 1.5*inch])
    dev_app_table.setStyle(TableStyle(appendix_table_style))
    story.append(dev_app_table)
    story.append(PageBreak())

    # Appendix D: Complete Geographic Data
    story.append(Paragraph("Appendix D: Complete Geographic Data", subheading_style))
    geo = ga_data.get('geo_data', [])

    # D.1 All Countries
    story.append(Paragraph("All Countries", ParagraphStyle(
        'AppendixSub', parent=styles['Normal'], fontSize=10, spaceBefore=10,
        spaceAfter=6, fontName='Helvetica-Bold'
    )))
    country_agg = {}
    for loc in geo:
        c = loc.get('country', 'Unknown')
        country_agg[c] = country_agg.get(c, 0) + loc.get('sessions', 0)
    total_geo = sum(country_agg.values())
    country_app_data = [['Country', 'Sessions', '% of Total']]
    for country, sessions in sorted(country_agg.items(), key=lambda x: x[1], reverse=True):
        pct = (sessions / total_geo * 100) if total_geo else 0
        country_app_data.append([country, f'{sessions:,}', f'{pct:.1f}%'])
    country_app_table = Table(country_app_data, colWidths=[2.5*inch, 1.5*inch, 1.5*inch])
    country_app_table.setStyle(TableStyle(appendix_table_style))
    story.append(country_app_table)
    story.append(Spacer(1, 12))

    # D.2 All Regions
    story.append(Paragraph("All Regions", ParagraphStyle(
        'AppendixSub2', parent=styles['Normal'], fontSize=10, spaceBefore=10,
        spaceAfter=6, fontName='Helvetica-Bold'
    )))
    region_agg = {}
    for loc in geo:
        r = loc.get('region', 'Unknown')
        region_agg[r] = region_agg.get(r, 0) + loc.get('sessions', 0)
    region_app_data = [['Region', 'Sessions', '% of Total']]
    for region, sessions in sorted(region_agg.items(), key=lambda x: x[1], reverse=True):
        pct = (sessions / total_geo * 100) if total_geo else 0
        region_app_data.append([region, f'{sessions:,}', f'{pct:.1f}%'])
    region_app_table = Table(region_app_data, colWidths=[2.5*inch, 1.5*inch, 1.5*inch])
    region_app_table.setStyle(TableStyle(appendix_table_style))
    story.append(region_app_table)
    story.append(Spacer(1, 12))

    # D.3 All Cities
    story.append(Paragraph("All Cities", ParagraphStyle(
        'AppendixSub3', parent=styles['Normal'], fontSize=10, spaceBefore=10,
        spaceAfter=6, fontName='Helvetica-Bold'
    )))
    city_app_data = [['City', 'Region', 'Country', 'Sessions']]
    for loc in sorted(geo, key=lambda x: x.get('sessions', 0), reverse=True):
        city_app_data.append([
            loc.get('city', 'Unknown'), loc.get('region', 'Unknown'),
            loc.get('country', 'Unknown'), f"{loc.get('sessions', 0):,}"
        ])
    city_app_table = Table(city_app_data, colWidths=[1.5*inch, 1.5*inch, 1.5*inch, 1.5*inch])
    city_app_table.setStyle(TableStyle(appendix_table_style))
    story.append(city_app_table)

    # Build with header/footer
    doc.build(story, onFirstPage=lambda c, d: None, onLaterPages=_header_footer)

    log.info(f"Google Analytics report generated: {output_path}")


def export_design_kit(ga_data: Dict[str, Any], output_dir: str,
                      client_name: str = "Client",
                      prepared_by: str = "Siege Analytics",
                      branding_key: Optional[str] = None) -> None:
    """
    Export a complete design kit for InDesign/Illustrator handoff.

    Produces a folder structure with separated assets that a designer can
    use to build a custom report layout:

        output_dir/
            charts/          8 SVG vector chart files
            charts-png/      8 high-resolution PNG chart files (300 DPI)
            tables/          CSV exports of all data tables
            text/            report_text.md with all narrative sections
            metadata.yaml    client name, dates, KPIs, summary stats

    Args:
        ga_data: Google Analytics data dictionary
        output_dir: Root directory for the design kit
        client_name: Client name for metadata
        prepared_by: Preparer name for metadata
        branding_key: Optional branding template key

    Raises:
        OSError: If directory creation or file I/O fails.
        KeyError: If expected keys are missing from ga_data.
    """
    import csv
    try:
        import yaml
        _has_yaml = True
    except ImportError:
        _has_yaml = False

    kit = Path(output_dir)
    charts_dir = kit / 'charts'
    charts_png_dir = kit / 'charts-png'
    tables_dir = kit / 'tables'
    text_dir = kit / 'text'

    for d in [charts_dir, charts_png_dir, tables_dir, text_dir]:
        d.mkdir(parents=True, exist_ok=True)

    date_range = ga_data['date_range']
    totals = ga_data['totals']
    changes = ga_data['changes']

    # ── 1. Charts (SVG + PNG) ──
    chart_funcs = [
        ('traffic_trends', create_traffic_trend_chart),
        ('traffic_sources', create_traffic_sources_chart),
        ('device_breakdown', create_device_breakdown_chart),
        ('geo_country', create_geo_country_chart),
        ('geo_region', create_geo_region_chart),
        ('geo_city', create_geo_city_scatter),
        ('geo_continent', create_continent_donut_chart),
    ]
    has_prior_chart = bool(ga_data.get('prior_daily_data', {}).get('sessions'))
    if has_prior_chart:
        chart_funcs.append(('period_comparison', create_period_comparison_chart))

    for name, func in chart_funcs:
        chart_path = func(ga_data, vector_export_path=str(charts_dir / f'{name}.svg'))
        if chart_path and Path(chart_path).exists():
            import shutil
            shutil.copy2(chart_path, charts_png_dir / f'{name}.png')

    # ── 2. Tables (CSV) ──
    # metadata lists only the tables this export writes, not every CSV that
    # happens to be in the folder.
    written_tables: List[str] = []

    def _open_table(name: str) -> TextIO:
        written_tables.append(name)
        return open(tables_dir / name, 'w', newline='', encoding='utf-8')

    # Daily performance
    daily = ga_data['daily_data']
    with _open_table('daily_performance.csv') as f:
        w = csv.writer(f)
        w.writerow(['Date', 'Sessions', 'Users', 'Pageviews', 'Bounce Rate (%)', 'Avg Duration (s)'])
        for i in range(len(daily['dates'])):
            w.writerow([daily['dates'][i], daily['sessions'][i], daily['users'][i],
                        daily['pageviews'][i], f"{daily['bounce_rate'][i]:.1f}",
                        f"{daily['avg_duration'][i]:.0f}"])

    # Traffic sources
    with _open_table('traffic_sources.csv') as f:
        w = csv.writer(f)
        w.writerow(['Source', 'Medium', 'Sessions', 'Users', 'Bounce Rate (%)', 'Avg Duration (s)'])
        for src in sorted(ga_data['traffic_sources'], key=lambda x: x['sessions'], reverse=True):
            w.writerow([src['source'], src['medium'], src['sessions'], src['users'],
                        f"{src['bounce_rate']:.1f}", f"{src['avg_duration']:.1f}"])

    # Top pages
    with _open_table('top_pages.csv') as f:
        w = csv.writer(f)
        w.writerow(['Page', 'Pageviews', 'Unique Views', 'Avg Time (s)', 'Bounce Rate (%)', 'Exit Rate (%)'])
        for p in ga_data['top_pages']:
            w.writerow([p['page'], p['pageviews'], _format_optional(p.get('unique_views'), 'd'),
                        f"{p['avg_time']:.1f}", f"{p['bounce_rate']:.1f}", _format_optional(p.get('exit_rate'), '.1f')])

    # Geographic data
    with _open_table('geographic.csv') as f:
        w = csv.writer(f)
        w.writerow(['Country', 'Region', 'City', 'Continent', 'Sessions', 'Users'])
        for loc in sorted(ga_data['geo_data'], key=lambda x: x.get('sessions', 0), reverse=True):
            w.writerow([loc.get('country', ''), loc.get('region', ''), loc.get('city', ''),
                        loc.get('continent', ''), loc.get('sessions', 0), loc.get('users', 0)])

    # Device breakdown
    with _open_table('devices.csv') as f:
        w = csv.writer(f)
        w.writerow(['Device', 'Sessions', 'Bounce Rate (%)'])
        for d in ga_data['devices']:
            w.writerow([d['device'], d['sessions'], f"{d['bounce_rate']:.1f}"])

    # KPI summary
    with _open_table('kpi_summary.csv') as f:
        w = csv.writer(f)
        w.writerow(['Metric', 'Value', 'Change vs Prior (%)'])
        w.writerow(['Sessions', totals['sessions'], _format_optional(changes['sessions'], '+.1f')])
        w.writerow(['Users', totals['users'], _format_optional(changes['users'], '+.1f')])
        w.writerow(['Pageviews', totals['pageviews'], _format_optional(changes.get('pageviews'), '+.1f')])
        w.writerow(['Avg Bounce Rate', _format_optional(totals['avg_bounce_rate'], '.1f', '%'),
                    _format_optional(changes['bounce_rate'], '+.1f')])
        w.writerow(['Avg Session Duration', f"{totals['avg_session_duration']:.0f}s", _format_optional(changes['duration'], '+.1f')])
        w.writerow(['Pages per Session', f"{totals['pages_per_session']:.2f}", ""])

    # Period comparison (if available)
    prior = ga_data.get('prior_period')
    if prior:
        with _open_table('period_comparison.csv') as f:
            w = csv.writer(f)
            w.writerow(['Metric', 'Current Period', 'Prior Period', 'Change'])
            # A prior value the data does not carry is N/A, never a fabricated 0.
            w.writerow(['Sessions', totals['sessions'], _format_optional(prior.get('sessions'), ''),
                        _format_optional(changes['sessions'], '+.1f', '%')])
            w.writerow(['Users', totals['users'], _format_optional(prior.get('users'), ''),
                        _format_optional(changes['users'], '+.1f', '%')])
            w.writerow(['Bounce Rate', _format_optional(totals['avg_bounce_rate'], '.1f', '%'),
                        _format_optional(prior.get('avg_bounce_rate'), '.1f', '%'),
                        _format_optional(changes['bounce_rate'], '+.1f', ' pts')])
            w.writerow(['Avg Duration', f"{totals['avg_session_duration']:.0f}s",
                        _format_optional(prior.get('avg_session_duration'), '.0f', 's'),
                        _format_optional(changes['duration'], '+.1f', '%')])

    # The period-comparison outputs at these exact paths belong to this
    # function: the with-prior branches overwrite them on every export that has
    # a prior. Without a prior, remove them so an earlier export's comparison is
    # not shipped with this one. No other file in the folder is touched.
    stale_outputs = []
    if not prior:
        stale_outputs.append(tables_dir / 'period_comparison.csv')
    if not has_prior_chart:
        stale_outputs += [charts_dir / 'period_comparison.svg',
                          charts_png_dir / 'period_comparison.png']
    for stale in stale_outputs:
        if stale.exists():
            stale.unlink()
            log.info(f"Removed {stale} from an earlier export; this export has no prior period")

    # Longitudinal / YoY
    longitudinal = ga_data.get('longitudinal', {})
    if longitudinal:
        with _open_table('year_over_year.csv') as f:
            w = csv.writer(f)
            w.writerow(['Year', 'Sessions', 'Users', 'Pageviews'])
            for year in sorted(longitudinal.keys()):
                yd = longitudinal[year]
                w.writerow([year, yd['sessions'], yd['users'], yd['pageviews']])

    # ── 3. Report text (Markdown) ──
    insights = generate_insights(ga_data)
    recommendations = generate_recommendations(ga_data)

    lines = [
        f"# {client_name}",
        "## Google Analytics Performance Report",
        "",
        f"**Date Range:** {date_range['start']} to {date_range['end']}",
        f"**Prepared by:** {prepared_by}",
        "",
        "---",
        "",
        "## Executive Summary",
        "",
        "| Metric | Value | Change vs Prior |",
        "|--------|-------|-----------------|",
        f"| Sessions | {totals['sessions']:,} | {_format_optional(changes['sessions'], '+.1f', '%')} |",
        f"| Users | {totals['users']:,} | {_format_optional(changes['users'], '+.1f', '%')} |",
        f"| Pageviews | {totals['pageviews']:,} | {_format_optional(changes.get('pageviews'), '+.1f', '%')} |",
        f"| Bounce Rate | {_format_optional(totals['avg_bounce_rate'], '.1f', '%')} | "
        f"{_format_optional(changes['bounce_rate'], '+.1f', ' pts')} |",
        f"| Avg Duration | {totals['avg_session_duration']:.0f}s | {_format_optional(changes['duration'], '+.1f', '%')} |",
        f"| Pages/Session | {totals['pages_per_session']:.2f} | |",
        "",
    ]

    best_day = ga_data.get('best_day')
    worst_day = ga_data.get('worst_day')
    if best_day:
        lines.append(f"**Best Day:** {best_day['date']} ({best_day['sessions']:,} sessions)")
    if worst_day:
        lines.append(f"**Lowest Day:** {worst_day['date']} ({worst_day['sessions']:,} sessions)")
    lines.append("")

    lines.append("## Key Insights")
    lines.append("")
    for insight in insights:
        lines.append(f"- {insight}")
    lines.append("")

    lines.append("## Recommendations")
    lines.append("")
    for i, rec in enumerate(recommendations, 1):
        lines.append(f"{i}. {rec}")
    lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## Chart Inventory")
    lines.append("")
    lines.append("| File | Description |")
    lines.append("|------|-------------|")
    lines.append("| traffic_trends | Daily sessions and users over the date range |")
    lines.append("| traffic_sources | Top traffic sources (organic, direct, social, etc.) |")
    lines.append("| device_breakdown | Desktop vs mobile vs tablet split |")
    lines.append("| geo_country | Sessions by country |")
    lines.append("| geo_region | Sessions by state/region |")
    lines.append("| geo_city | City-level session distribution |")
    lines.append("| geo_continent | Continental traffic breakdown |")
    if has_prior_chart:
        lines.append("| period_comparison | Current vs prior period daily overlay |")
    lines.append("")
    lines.append("Charts are available as SVG (vector, editable) in `charts/` and PNG (raster, 300 DPI) in `charts-png/`.")

    with open(text_dir / 'report_text.md', 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))

    # ── 4. Metadata (YAML or plain text) ──
    metadata = {
        'client_name': client_name,
        'prepared_by': prepared_by,
        'branding_key': branding_key,
        'date_range': {'start': date_range['start'], 'end': date_range['end']},
        'totals': {
            'sessions': _safe_int(totals.get('sessions', 0)),
            'users': _safe_int(totals.get('users', 0)),
            'pageviews': _safe_int(totals.get('pageviews', 0)),
            'avg_bounce_rate': (
                float(round(totals['avg_bounce_rate'], 1))
                if totals.get('avg_bounce_rate') is not None else None
            ),
            'avg_session_duration': float(round(totals['avg_session_duration'], 0)),
            'pages_per_session': float(round(totals['pages_per_session'], 2)),
        },
        'changes_vs_prior': {
            key: float(round(changes[key], 1)) if changes.get(key) is not None else None
            for key in ('sessions', 'users', 'pageviews', 'bounce_rate', 'duration')
        },
        'chart_files': [name for name, _ in chart_funcs],
        'table_files': sorted(written_tables),
    }

    if _has_yaml:
        with open(kit / 'metadata.yaml', 'w', encoding='utf-8') as f:
            yaml.dump(metadata, f, default_flow_style=False, sort_keys=False)
    else:
        # Fallback: write as readable text
        with open(kit / 'metadata.txt', 'w', encoding='utf-8') as f:
            for k, v in metadata.items():
                if isinstance(v, dict):
                    f.write(f"\n{k}:\n")
                    for kk, vv in v.items():
                        f.write(f"  {kk}: {vv}\n")
                elif isinstance(v, list):
                    f.write(f"\n{k}:\n")
                    for item in v:
                        f.write(f"  - {item}\n")
                else:
                    f.write(f"{k}: {v}\n")

    log.info(f"Design kit exported: {kit}")

def main():
    """Main demonstration function."""
    print("=" * 80)
    print("Enhanced Google Analytics Report Generator")
    print("=" * 80)

    # Generate sample data for last 30 days
    end_date = datetime.now()
    start_date = end_date - timedelta(days=30)

    print(f"\nGenerating sample data for {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}...")
    ga_data = generate_sample_ga_data(start_date, end_date)

    print(f"  Total Users: {ga_data['totals']['users']:,}")
    print(f"  Total Sessions: {ga_data['totals']['sessions']:,}")
    print(f"  Avg Bounce Rate: {_format_optional(ga_data['totals']['avg_bounce_rate'], '.1f', '%')}")

    # Generate PDF report
    output_path = "ga_performance_report.pdf"
    print(f"\nGenerating PDF report: {output_path}...")

    generate_ga_report_pdf(
        ga_data=ga_data,
        output_path=output_path,
        client_name="Demo Company",
        report_title="Website Analytics Report"
    )

    print(f"\nReport generated successfully: {output_path}")
    print("\nReport includes:")
    print("  - Executive Summary")
    print("  - KPI Dashboard with metric cards")
    print("  - Traffic Trends chart")
    print("  - Traffic Sources analysis")
    print("  - Device breakdown")
    print("  - Top Pages performance table")
    print("  - Geographic distribution")
    print("  - Automated Insights")
    print("  - Actionable Recommendations")


if __name__ == "__main__":
    main()
