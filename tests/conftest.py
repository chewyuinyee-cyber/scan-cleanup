import os
import tempfile

# Also inherited by spawned workers; tests never write into the user's job library.
_directory = tempfile.TemporaryDirectory(prefix='yuins-tests-')
os.environ['YUINS_DATA'] = _directory.name
