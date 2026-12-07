from datetime import datetime, time
from zoneinfo import ZoneInfo
from subprocess import CalledProcessError

from shiny import App, ui, render, req, reactive
from pandas import DataFrame

from core.data.constants import (
    ayanamsas, divisional_choices
)
from core.misc.stdout_to_pd import read_stdout
from core.misc.misc_functions import chart_kwargs, parse_time
from core.chart.chart import chart
from core.chart.chart_helpers import sun_rise_set
from core.panchanga.panchanga import Panchanga
from core.dasas.vimsottari_dasa import vimsottari_dasa
from core.tajaka.sol_cross import sol_cross
from core.app.icons import (
    icon_gear, icon_om_calendar, icon_load, icon_save
)
from core.app.custom_nav_panel import (
    custom_nav_panel, dasa_sub_levels
)
from core.app.time_input import input_time
from core.app.helper import dasa_offset_text
from core.app.connect_to_birthsdb import (
    get_charts, save_chart, delete_chart
)
from core.misc.birth_event import BirthEvent
from core.sweadaptor.swisseph_adaptor import SwissEphAdaptor

# Default time of now for chart initialisation
now = datetime.now()

# CSS style to remove button borders:
make_button_icon = (
    'background: transparent; border: none; '
    'color: inherit; padding: 4px 8px;'
)

divisional_choices_flat = {
    k: v for inner in divisional_choices.values() for k, v in inner.items()
}

natal_ui = custom_nav_panel(id = 'natal')

tājaka_ui = custom_nav_panel(id = 'tājaka')

settings_ui = ui.nav_panel(
    '',
    ui.accordion(
        ui.accordion_panel(
            'Visual',
            ui.input_select(
                id = 'chart_style', label = 'Chart style',
                choices = ['South Indian', 'North Indian']
            )
        ),
        ui.accordion_panel(
            'Calculation',
            ui.input_select(
                id = 'b_ayanamsa', label = 'Ayanāṁśa',
                choices = ayanamsas, selected = 'True Pushya (PVRN Rao)'
            ),
            ui.input_radio_buttons(
                id = 'tājaka_return_type', label = 'Tājaka return type',
                choices = ['Tropical', 'Sidereal'], inline = True
            )
        )
    ),
    icon = icon_gear
)

app_ui = ui.page_sidebar(
    # Sidebar needs to be open so that the birth inputs (e.g. date, time, 
    # ayanāṁśa) are initialised.
    ui.sidebar(
        ui.output_ui(id = 'birth_input'),
        title = 'Birth inputs', open = 'open', id = 'sidebar'
    ),
    ui.include_js(path = 'core/js/custom.js'),
    ui.navset_card_underline(
        natal_ui,
        tājaka_ui,
        ui.nav_spacer(),
        settings_ui,
        ui.nav_control(ui.input_dark_mode(id = 'dark_mode')),
        id = 'pill'
    ),
    # For AGPL compliance
    ui.tags.footer(
        ui.tags.p(
            'You can browse the source of this app ',
            ui.tags.a(
                'here', href = 'https://github.com/raneameya/navgraha',
                target = '_blank'
            ), '.',
            style = 'color: #6c757d; font-size: 0.85rem;'
        ),
        style = 'margin-top: 25px;'
    )
)

def server(input, output, session):

    @reactive.effect
    def close_sidebar():
        # Close sidebar when app initially loads.
        ui.update_sidebar(id = 'sidebar', show = False)

    @render.data_frame
    @reactive.event(input.search_place)
    def filtered_places():
        # Filter file for only matches to entered birth place
        cmd = ['rg', '-i', input.b_place().strip(), 'places.txt']
        colnames = [
            'geonameid', 'name', 'asciiname', 'latitude', 'longitude',
            'country code', 'elevation', 'population', 'timezone'
        ]
        colnames_ord = [
            'asciiname', 'country code', 'latitude', 'longitude', 'timezone'
        ]
        try:
            places = read_stdout(
                cmd = cmd, reader = 'csv', sep = '\t', col_names = colnames
            )
            places.sort_values(
                by = ['population'], ascending = False, inplace = True
            )
            return render.DataGrid(
                places[colnames_ord], selection_mode = 'rows'
            )
        except CalledProcessError as cpe:
            error_msg = (
                f'{input.b_place()} not found in place list. '
                f'Please enter coordinates & timezone manually'
            )
            ui.notification_show(error_msg, type = 'error', duration = 3)
            return render.DataGrid(DataFrame(columns = colnames_ord))

    @reactive.effect
    @reactive.event(input.search_place)
    def show_filtered_places():
        # Modal containing places
        m = ui.modal(
            ui.output_data_frame(id = 'filtered_places'),
            title = 'Click on a place to confirm details',
            easy_close = True,
            size = 'xl'
        )
        ui.modal_show(m)

    @reactive.effect
    @reactive.event(input.save_birth)
    def ask_user_chart_name():
        m = ui.modal(
            ui.input_text(
                id = 'chart_name', label = '', placeholder = 'Enter name...'
            ),
            footer = ui.div(
                ui.input_action_button(
                    id = 'confirm_save_birth', 
                    label = 'Save', 
                    class_ = 'btn-primary'
                ),
                ui.modal_button(
                    label = 'Cancel', class_ = 'btn-secondary'
                ),
                style = 'display: flex; justify-content: flex-end; gap: 10px;'
            ),
            title = 'Save chart',
            easy_close = True,
            size = 's'
        )
        ui.modal_show(m)

    @reactive.effect
    @reactive.event(input.confirm_save_birth)
    def write_birth_to_db():
        name = input.chart_name().strip()
        # Ensure non empty name
        req(name)
        be = birth_event()
        save_chart(
            name = name, 
            birth = be.dt.strftime('%Y-%m-%d %H:%M:%S'), 
            latitude = be.latitude, 
            longitude = be.longitude, 
            timezone = be.dt.tzinfo.key,
            place = be.place
        )
        ui.modal_remove()
        ui.notification_show(
            f'''{name}'s chart saved to local database.''', 
            type = 'message', duration = 3
        )

    # Update values in input fields based on place selection by user
    @reactive.effect
    def update_birth_data_selected():
        place_selected = filtered_places.data_view(selected = True)
        req(not place_selected.empty)
        lon, lat, place, tz = tuple(place_selected[
            ['longitude', 'latitude', 'asciiname', 'timezone']
        ].iloc[0])
        # Updating inputs for user feedback should be in isolate scope
        # to avoid unnecessary reactive triggering
        with reactive.isolate():
            ui.update_numeric(id = 'b_lon', value = lon)
            ui.update_numeric(id = 'b_lat', value = lat)
            ui.update_text(id = 'b_tz', value = tz)
            ui.update_text(id = 'b_place', value = place)
            # Close the place search modal user clicks on row
            ui.modal_remove()
            # Close sidebar when user selects place
            ui.update_sidebar(id = 'sidebar', show = False)

    # Define reactive value to refresh birth table when user deletes a chart
    refresh_births = reactive.Value(0)

    # Load table of birth data, triggers when user clicks on load birth
    @render.data_frame
    @reactive.event(input.load_all_births, refresh_births)
    def load_births_df():
        saved_charts = get_charts()
        return render.DataGrid(
            saved_charts, selection_mode = 'rows', 
            filters = len(saved_charts) > 10
        )

    # Show user table of saved birthdates when load all births is clicked
    @reactive.effect
    @reactive.event(input.load_all_births)
    def show_saved_charts():
        # Modal showing all charts of saves birth data
        m = ui.modal(
            ui.output_data_frame(id = 'load_births_df'),
            title = 'Select chart',
            footer = ui.div(
                # Delete chart button has a smaller size to avoid 
                # unintentional click
                ui.input_action_button(
                    id = 'delete_chart', 
                    label = 'Delete Selected', 
                    class_ = 'btn-outline-danger btn-sm' # Small, outline style
                ),
                # Non destructive actions
                ui.div(
                    ui.input_action_button(
                        id = 'load_chart', 
                        label = 'Load', 
                        class_ = 'btn-primary'
                    ),
                    ui.modal_button(label = 'Close', class_ = 'btn-secondary'),
                    style = 'display: flex; gap: 10px;'
                ),
                style = (
                    'display: flex; justify-content: space-between; '
                    'align-items: center; width: 100%;'
                )
            ),
            easy_close = True,
            size = 'xl'
        )
        ui.modal_show(m)

    # Update birth details when user clicks on chart to load
    @reactive.effect
    @reactive.event(input.load_chart)
    def load_selected_birth_data():
        chart_selected = load_births_df.data_view(selected = True)
        req(not chart_selected.empty)
        chart_id, name, birth_datetime, place, lat, lon, tz = tuple(
            chart_selected[
                ['ID', 'Name', 'Birth', 'Place', 'Latitude',
                'Longitude', 'Timezone']
            ].iloc[0]
        )
        birth_datetime = datetime.strptime(birth_datetime, '%Y-%m-%d %H:%M:%S')
        b_date = birth_datetime.date()
        b_time = birth_datetime.strftime('%H:%M:%S')
        # Updating inputs for user feedback in isolate scope to avoid 
        # unnecessary reactive triggering. Technically not required as 
        # long as inputs aren't being read - defensive programming
        with reactive.isolate():
            ui.update_date(id = 'b_date', value = b_date)
            # Custom update time bit - requires JS which 
            # is present in custom.js
            session.send_input_message('b_time', {'value': b_time})
            ui.update_numeric(id = 'b_lon', value = lon)
            ui.update_numeric(id = 'b_lat', value = lat)
            ui.update_text(id = 'b_tz', value = tz)
            ui.update_text(id = 'b_place', value = place)
            # Close the place search modal user clicks on chart to load
            ui.modal_remove()
            # Close sidebar when user selects place
            ui.update_sidebar(id = 'sidebar', show = False)
        ui.notification_show(
            f'''{name}'s chart loaded.''', type = 'message', duration = 3
        )

    @reactive.effect
    @reactive.event(input.delete_chart)
    def delete_chart_from_db():
        chart_selected = load_births_df.data_view(selected = True)
        # Ensure a row is actually selected before trying to delete
        if chart_selected.empty:
            ui.notification_show(
                'Please select a chart from the table to delete.', 
                type = 'warning', duration = 3
            )
        else:
            chart_id = chart_selected.iloc[0]['ID'] # gives a numpy.int64
            chart_name = chart_selected.iloc[0]['Name']
            # Delete from database. Need to convert chart_id from numpy.int64 
            # to py int otherwise delete fails
            delete_chart(chart_id = int(chart_id))
            # Trigger the table to re-query SQLite
            refresh_births.set(refresh_births.get() + 1)
            ui.notification_show(
                f'''{chart_name}'s chart deleted.''', 
                type = 'message', duration = 3
            )
        return None

    # Create BirthEvent instance. Seed object containing all info to create 
    # a chart (be needs user preferences like ayanāṁśa, house system, etc.)
    @reactive.calc
    def birth_event():
        # Default to today unless date is valid
        b_date = input.b_date() or datetime.today()
        # Get hr, min, sec from time input which is text
        b_hr, b_mi, b_sc = parse_time(input.b_time())
        # Don't take a reactive dependency on place input
        with reactive.isolate():
            place = input.b_place()
            # Avoid downstream computation if place is empty
            req(place)
        be = BirthEvent(
            dt = datetime.combine(
                date = b_date, 
                time = time(b_hr, b_mi, b_sc), 
                tzinfo = ZoneInfo(input.b_tz())
            ), 
            latitude = input.b_lat(), 
            longitude = input.b_lon(), 
            z_height = 0, 
            place = place
        )
        return be

    # Create SwissEphAdaptor object. This object combines birth data with 
    # calculation preferences (e.g. ayanāṁśa, house system, etc.)
    @reactive.calc
    def swisseph_adaptor():
        se = SwissEphAdaptor(
            base_path = './swisseph-master/',
            binary = 'swetest', 
            birth_event = birth_event(),
            ayanamsa = input.b_ayanamsa(),
            house = 'W',
            output_cols = 'TPlLsBj',
            ephemeris_path = 'ephe'
        )
        return se

    @reactive.calc
    def natal_chart():
        '''
        Return a chart object that can be reused across the app
        '''
        return chart(swisseph_adaptor = swisseph_adaptor())

    @reactive.calc
    def natal_divisional():
        return getattr(
            natal_chart().divisionals, input.natal_varga()
        )

    @render.plot
    def natal_plot():
        return natal_divisional().chart_plot(
            dark = input.dark_mode() == 'dark',
            style = input.chart_style(),
            title = divisional_choices_flat[input.natal_varga()]
        )

    @render.data_frame
    def natal_table():
        return natal_divisional().display_table

    @render.data_frame
    def natal_panchanga_df():
        return Panchanga(birth_chart = natal_chart()).df()

    @reactive.calc
    def natal_vimsottari_dasa():
        return vimsottari_dasa(
            chart = natal_chart(),
            divisional = input.natal_varga(),
            sub_dasa_level = int(input.natal_vimsottari_dasa_sub_level()),
            dasa_offset_days = input.natal_dasa_offset_days(),
            trunc_intervals = True
        )

    @render.data_frame
    def natal_vimsottari_dasa_df():
        dasas = natal_vimsottari_dasa()
        # Adjust number below to increase/decrease table height
        return render.DataGrid(
            data = dasas.dasa_to_df(), height = f'{input.height() - 250}px',
            filters = int(input.natal_vimsottari_dasa_sub_level()) > 0
        )

    @render.ui
    def natal_info():
        # To give user feedback about birth place & time selection
        return ui.div(
            natal_chart().repr_str, 
            ui.input_action_link(
                id = 'natal_panchanga',
                label = icon_om_calendar,
                style = 'margin-left: 20px;'
            )
        )

    @reactive.effect
    @reactive.event(input.natal_panchanga)
    def natal_panchanga_modal():
        m = ui.modal(
            ui.output_data_frame(id = 'natal_panchanga_df'),
            ui.output_text_verbatim(id = 'natal_sun_rise_set'),
            title = 'Pañcāṅga', footer = None, easy_close = True
        )
        ui.modal_show(modal = m)

    @render.text
    def natal_sun_rise_set():
        sunrise, sunset, sunrise_next = sun_rise_set(
            birth_chart = natal_chart()
        )
        return '\n'.join([
            'Sunrise: ' + sunrise.strftime('%H:%M:%S (%d %b)'), 
            'Sunset: ' + sunset.strftime('%H:%M:%S (%d %b)')
        ])

    @render.text
    def natal_dasa_offset_info():
        dasa_offset_days = natal_vimsottari_dasa().dasa_offset_days
        return dasa_offset_text(dasa_offset_days)

    @reactive.calc
    def tājaka_chart():
        args = chart_kwargs(
            chart = natal_chart(),
            dt = sol_cross(
                yr = int(input.tājaka_year()),
                birth_crt = natal_chart(),
                tropical = input.tājaka_return_type() == 'Tropical'
            )
        )
        return chart(**args)

    @reactive.calc
    def tājaka_divisional():
        return getattr(tājaka_chart().divisionals, input.tājaka_varga())

    @render.plot
    def tājaka_plot():
        return tājaka_divisional().chart_plot(
            dark = (input.dark_mode() == 'dark'),
            style = input.chart_style(),
            title = divisional_choices_flat[input.tājaka_varga()]
        )

    @render.data_frame
    def tājaka_table():
        out = tājaka_divisional().display_table
        return out
 
    @render.data_frame
    def tājaka_panchanga_df():
        p = Panchanga(birth_chart = tājaka_chart())
        return p.df()

    @render.ui
    def tājaka_info():
        return ui.div(
            tājaka_chart().repr_str, 
            ui.input_action_link(
                id = 'tājaka_panchanga',
                label = icon_om_calendar,
                style = 'margin-left: 20px;'
            )
        )

    @reactive.effect
    @reactive.event(input.tājaka_panchanga)
    def tājaka_panchanga_modal():
        m = ui.modal(
            ui.output_data_frame(id = 'tājaka_panchanga_df'),
            ui.output_text_verbatim(id = 'tājaka_sun_rise_set'),
            title = 'Pañcāṅga', footer = None, easy_close = True
        )
        ui.modal_show(modal = m)

    @render.text
    def tājaka_sun_rise_set():
        sunrise, sunset, sunrise_next = sun_rise_set(
            birth_chart = tājaka_chart()
        )
        return '\n'.join([
            'Sunrise: ' + sunrise.strftime('%H:%M:%S (%d %b)'), 
            'Sunset: ' + sunset.strftime('%H:%M:%S (%d %b)')
        ])

    @reactive.calc
    def tājaka_vimsottari_dasa():
        return vimsottari_dasa(
            chart = tājaka_chart(),
            divisional = input.tājaka_varga(),
            sub_dasa_level = int(input.tājaka_vimsottari_dasa_sub_level()),
            dasa_offset_days = input.tājaka_dasa_offset_days(),
            trunc_intervals = True,
            lifespan = 1
        )

    @render.text
    def tājaka_dasa_offset_info():
        dasa_offset_days = tājaka_vimsottari_dasa().dasa_offset_days
        return dasa_offset_text(dasa_offset_days)

    @render.data_frame
    def tājaka_vimsottari_dasa_df():
        dasas = tājaka_vimsottari_dasa()
        return render.DataGrid(
            data = dasas.dasa_to_df(),
            # Adjust number below to increase/decrease table height
            height = f'{input.height() - 300}px',
            filters = int(input.tājaka_vimsottari_dasa_sub_level()) > 0
        )

    @render.ui
    def birth_input():
        birth_toolbar = ui.div(
            ui.input_action_button(
                id = 'save_birth',
                label = icon_save,
                title = 'Save birth',
                style = make_button_icon
            ),
            ui.input_action_button(
                id = 'load_all_births',
                label = icon_load,
                title = 'Load birth',
                style = make_button_icon
            )
        )
        ui_out = ui.row(
            birth_toolbar,
            ui.input_date(
                id = 'b_date',
                label = 'Date',
                value = datetime.today().strftime('%Y-%m-%d'),
                format = 'yyyy-mm-dd',
                weekstart = 0,
                autoclose = True
            ),
            input_time(
                id = 'b_time',
                label = 'Time',
                value = datetime.now().strftime('%H:%M:%S'),
                step = 1
            ),
            ui.input_text(
                id = 'b_place',
                label = 'Place',
                value = 'Glenorchy'
            ),
            ui.input_numeric(
                id = 'b_lon',
                label = 'Longitude',
                value = 168.38664,
                min = -180,
                max = 180
            ),
            ui.input_numeric(
                id = 'b_lat',
                label = 'Latitude',
                value = -44.85036,
                min = -90,
                max = 90
            ),
            ui.input_text(
                id = 'b_tz',
                label = 'Timezone',
                value = 'Pacific/Auckland'
            ),
            ui.input_action_button(
                id = 'search_place',
                label = 'Search places'
            )
        )
        return ui_out

    @render.ui
    def tājaka_year_choices():
        return ui.input_select(
            id = 'tājaka_year',
            label = '',
            choices = list(range(1900, 2200, 1)),
            selected = (
                now.year - 1 if input.b_date().month > now.month
                else now.year - 1 
                if (
                    input.b_date().day > now.day
                    and input.b_date().month == now.month
                )
                else now.year
            )
        )

app = App(app_ui, server)
