"""Array Constant definitions for dropdown select options"""
import importlib
import json

DATA_TYPES = (
    'CIRCULAR DICHROISM SPECTROSCOPY',
    'CONTINUOUS MASS SPECTRUM',
    'CYCLIC VOLTAMMETRY',
    'DIFFERENTIAL SCANNING CALORIMETRY',
    'DLS ACF',
    'DLS intensity',
    'Emissions',
    'GAS CHROMATOGRAPHY',
    'GEL PERMEATION CHROMATOGRAPHY',
    'HPLC UV-VIS',
    'INFRARED INTERFEROGRAM',
    'INFRARED PEAK TABLE',
    'INFRARED SPECTRUM',
    'INFRARED TRANSFERED SPECTRUM',
    'MASS SPECTRUM',
    'MASS TIC',
    'NMP PEAK ASSIGNMENTS',
    'NMR FID',
    'NMR PEAK TABLE',
    'NMR SPECTRUM',
    'RAMAN SPECTRUM',
    'SINGLE CRYSTAL X-RAY DIFFRACTION',
    'SIZE EXCLUSION CHROMATOGRAPHY',
    'SORPTION-DESORPTION MEASUREMENT',
    'SQUID',
    'TENSIOMETRY',
    'THERMOGRAVIMETRIC ANALYSIS',
    'UV-VIS',
    'X-RAY DIFFRACTION',
    'LINEAR SWEEP VOLTAMMETRY',
)

DATA_CLASSES = (
    'XYPOINTS',
    'XYDATA',
    'PEAK TABLE'
)

DATA_LOOP_CLASSES = (
    'MULTI FILE',
    'SINGLE FILE (NTUPLES)'
)

XUNITS = (
    '%',
    '1/CM',
    '2Theta',
    'Ampere',
    'DEGREES CELSIUS',
    'G/MOL',
    'Hydrodynamic diameter (nm)',
    'HZ',
    'KELVIN',
    'KILOGRAM',
    'kPa',
    'Lag time (microseconds)',
    'm/z',
    'MICROMETERS',
    'MILIMETERS',
    'MILLILITERS',
    'MINUTES',
    'MOLECULAR MASS / DA',
    'NANOMETERS',
    'OHM',
    'p/p0',  # Normalaized dimension
    'SECONDS',
    'Voltage in V',
    'Voltage vs Ref',
    'Voltage vs Ref in V',
    'wavelength (nm)',
)

YUNITS = (
    'ABSORBANCE',
    'ACF (a.u.)',
    'Ampere',
    'ARBITRARY UNITS',
    'cm³*K',  # non-molar Susceptibility χ -> needs to be divided by amount of substance to get χ_m
    'Current in A',
    'COUNTS',
    'DEGREES CELSIUS',
    'DERIVATIVE WEIGHT (%/°C)',
    'ellipticity (deg cm2/dmol)',
    'Intensity',
    'KUBELKA-MUNK',
    'mAU',
    'ml/g',
    'mmol/g',
    'Molar Extinction (cm2/mmol) ',
    'Newton',
    'N/M2',
    'OHM',
    'REFLECTANCE',
    'relative intensity (%)',
    'SIGNAL',
    'TRANSMITTANCE',
    'Voltage in V',
    'W/g',
    'WEIGHT',
    'Weight %',
)

OPTIONS = {
    'DATA TYPE': DATA_TYPES,
    'DATA CLASS': DATA_CLASSES,
    'DATA_LOOP_CLASSES': DATA_LOOP_CLASSES,
    'XUNITS': XUNITS,
    'YUNITS': YUNITS,
    'VERSION': importlib.metadata.version('chemotion-converter-app')
}

def compose_options(rdf_path):
    with open(rdf_path, 'r', encoding='utf-8') as fp:  #
        rdf_content = json.load(fp)
    return OPTIONS | {'rdf': rdf_content}
