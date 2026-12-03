import argparse
import os


PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA_DIR = os.environ.get(
    "SS_MAMBA_DATA_DIR",
    "/data2/lzj/lab/Mamba_test/dataset",
)

def load_args():
    parser = argparse.ArgumentParser()

    # Pre training
    parser.add_argument('--dataset', type=str, default='PaviaU')
    parser.add_argument(
        '--data_dir',
        type=str,
        default=DEFAULT_DATA_DIR,
        help='Root directory containing the comparison dataset folders',
    )
    parser.add_argument('--train_num', type=int, default=20)
    parser.add_argument(
        '--split-mode',
        type=str,
        default='auto',
        choices=['auto', 'predefined', 'stratified_fixed_count', 'reference_protocol', 'legacy'],
        help='auto follows Mamba_test: predefined Train/Test files first, otherwise stratified_fixed_count',
    )
    parser.add_argument('--train-count-per-class', type=int, default=None)
    parser.add_argument('--sample-size', type=int, default=None)
    parser.add_argument('--seed', type=int, default=3407)
    parser.add_argument('--val-ratio', type=float, default=0.0)
    parser.add_argument('--runs', type=int, default=10)
    parser.add_argument('--output-root', type=str, default=os.path.join(PROJECT_ROOT, 'result'))
    parser.add_argument('--no-train-as-val', action='store_true')
    parser.add_argument(
        '--val_num',
        type=int,
        default=0,
        help='Total number of validation samples split proportionally across classes; 0 disables validation',
    )
    parser.add_argument('-windowsize', '--windowsize', dest='windowsize', type=int, default=13)
    parser.add_argument('--type', type=str, default='none')

    # training parameter
    parser.add_argument('--batch_size', type=int, default=512)
    parser.add_argument('--epoch', type=int, default=190)
    parser.add_argument('--lr', type=float, default=5e-4)
    parser.add_argument('--drop_rate', type=float, default=0.0)
    parser.add_argument('--lr_decay', type=float, default=0.5)
    parser.add_argument(
        '--lr_milestones',
        type=str,
        default='80,140,170',
        help='Comma-separated epoch milestones for MultiStepLR, e.g. 80,160',
    )

    # model parameter
    parser.add_argument('--model_id', type=int, default=2,
                        help='0: 1D, 1: 2D, 2: SS')
    
    parser.add_argument('--spe_windowsize', type=int, default=3)
    parser.add_argument('--spa_patch_size', type=int, default=3)
    parser.add_argument('--spe_patch_size', type=int, default=2)
    parser.add_argument('--hid_chans', type=int, default=64)
    parser.add_argument('--embed_dim', type=int, default=64)
    parser.add_argument('--depth', type=int, default=4)

    parser.add_argument('--use_bi', default=True, type=lambda x: (str(x).lower() == 'true'), help='use bidirection or not' )  
    parser.add_argument('--use_global', default=True, type=bool,
                        help='use token meaning or not') 
    parser.add_argument('--use_cls', default=True, type=bool,
                        help='use class tken or not') 
    parser.add_argument('--use_fu', default=True, type=lambda x: (str(x).lower() == 'true'),
                        help='use center augmentation fusion or not') 
    parser.add_argument(
        '--paper_protocol',
        default=False,
        type=lambda x: (str(x).lower() == 'true'),
        help='Use the paper sampling protocol where available, e.g. IndianPines 315-train split',
    )
      
    args = parser.parse_args()
    return args
