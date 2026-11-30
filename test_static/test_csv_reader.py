from pathlib import Path
from test_static.utils import HandleTestReader


def test_csv_duration_column():
    test_file = Path(__file__).parent / 'test_files/csv_ELE-65-1.csv'
    with HandleTestReader(str(test_file), 'csv_reader') as reader:
        table = reader.as_dict['tables'][0]
        assert len(table['rows']) == 774
        assert len(table['columns']) == 4
        assert table['columns'][3] == {'key': '3', 'name': 'Column #3 (duration_s)'}
        assert table['metadata']['column_03'] == 'duration_s'
        assert table['rows'][0][3] == '0.0'
        assert table['rows'][1][3] == '3.740894'
        assert table['rows'][-1][3] == '3523.061038'


def test_csv_without_datetime_has_no_duration_column(tmp_path):
    # time of day without a date must not be treated as a date+time column
    test_file = tmp_path / 'no_datetime.csv'
    test_file.write_text('time,value\n' + ''.join(f'10:{i:02d}:00,{i}.5\n' for i in range(30)))
    with HandleTestReader(str(test_file), 'csv_reader') as reader:
        table = reader.as_dict['tables'][0]
        assert len(table['rows']) == 30
        assert len(table['columns']) == 2
        assert all(len(row) == 2 for row in table['rows'])


def test_csv_ragged_rows_have_no_duration_column(tmp_path):
    # two table blocks with different column counts are merged into one table;
    # a duration value would not line up under a single column, so none is added
    test_file = tmp_path / 'ragged.csv'
    test_file.write_text(
        ''.join(f'2024-12-05 10:{i:02d}:00,1.0,2.0\n' for i in range(30)) +
        ''.join(f'2024-12-05 11:{i:02d}:00,1.0,2.0,3.0\n' for i in range(30))
    )
    with HandleTestReader(str(test_file), 'csv_reader') as reader:
        table = reader.as_dict['tables'][0]
        assert len(table['rows']) == 60
        assert 'duration_s' not in table['metadata'].values()
        assert [len(row) for row in table['rows']] == [3] * 30 + [4] * 30


def test_csv_duration_small_values_are_fixed_point(tmp_path):
    test_file = tmp_path / 'micro.csv'
    test_file.write_text(''.join(f'2024-12-05 10:00:00.{i * 50:06d},{i}.5\n' for i in range(30)))
    with HandleTestReader(str(test_file), 'csv_reader') as reader:
        table = reader.as_dict['tables'][0]
        assert len(table['columns']) == 3
        durations = [row[2] for row in table['rows']]
        assert durations[:3] == ['0.0', '0.00005', '0.0001']
        assert not any('e' in d for d in durations)
